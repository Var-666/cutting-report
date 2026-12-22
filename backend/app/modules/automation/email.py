from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.runtime.configuration_operations import AutomationSnapshots

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from datetime import datetime
from html import escape
from pathlib import Path
from time import monotonic

from app.config import Settings
from app.modules.automation.recipients import mailbox
from app.modules.automation.runtime import StaticAutomationSettings
from app.modules.reports.pdf import PdfRenderError, PdfService


class EmailConfigurationError(RuntimeError):
    pass


class EmailDeliveryFailure(RuntimeError):
    """The SMTP server has not accepted this attempt; retry is safe."""


class EmailPermanentFailure(EmailDeliveryFailure):
    """The relay explicitly rejected this message with a permanent SMTP error."""


class EmailDeliveryUnknown(RuntimeError):
    """Acceptance could not be determined; automatic retry is unsafe."""


class EmailRecipientsRefused(EmailDeliveryFailure):
    def __init__(self, recipients: dict, message_id: str, *, submitted: bool = True) -> None:
        super().__init__("SMTP 拒收部分或全部收件人")
        self.submitted = submitted
        self.recipients = recipients
        self.message_id = message_id


class EmailService:
    def __init__(
        self, settings: Settings, runtime: AutomationSnapshots | None = None,
        *, pdf_service: PdfService | None = None,
    ) -> None:
        self.settings = settings
        self.runtime = runtime or StaticAutomationSettings(settings)
        self.pdf_service = pdf_service or PdfService(
            operation_timeout_seconds=settings.pdf_render_timeout_seconds,
            coordination_path=settings.data_dir / ".coordination" / "pdf-render.lock",
        )

    @staticmethod
    def _configured(settings: Settings) -> bool:
        return bool(
            settings.smtp_enabled
            and settings.smtp_host
            and settings.smtp_from_email
        )

    @property
    def configured(self) -> bool:
        settings, _ = self.runtime.snapshot()
        return self._configured(settings)

    def status(self, *, settings_snapshot: Settings | None = None) -> dict:
        settings = settings_snapshot or self.runtime.snapshot()[0]
        return {
            "enabled": settings.smtp_enabled,
            "configured": self._configured(settings),
            "host": settings.smtp_host or None,
            "port": settings.smtp_port,
            "from_email": settings.smtp_from_email or None,
            "use_tls": settings.smtp_use_tls,
            "use_ssl": settings.smtp_use_ssl,
        }

    def send(
        self,
        delivery: dict,
        attachment: bytes | None,
        *,
        settings_snapshot: Settings | None = None,
        report_path: Path | None = None,
    ) -> str:
        settings = settings_snapshot or self.runtime.snapshot()[0]
        if not self._configured(settings):
            raise EmailConfigurationError("SMTP 尚未配置或未启用")

        message_id = delivery.get("message_id") or make_msgid(domain=settings.smtp_from_email.split("@")[-1])
        message = EmailMessage()
        message["Message-ID"] = message_id
        message["From"] = formataddr(
            (settings.smtp_from_name, settings.smtp_from_email)
        )
        try:
            recipients = list(dict.fromkeys(mailbox(value) for value in delivery["recipients"]))
            protected = {mailbox(key) for key, result in delivery.get("recipient_results", {}).items()
                         if result["status"] in {"accepted", "unknown"}}
        except ValueError as exc:
            raise EmailConfigurationError("收件人地址无效，尚未提交 SMTP") from exc
        if not recipients or protected.intersection(recipients):
            raise EmailConfigurationError("收件人为空或已接收、待核对，尚未提交 SMTP")
        message["To"] = ", ".join(recipients)
        message["Subject"] = delivery["subject"]
        intro = delivery.get("message_body", "")
        if delivery.get("ai_status") == "statistics_only":
            intro = f"{intro}\n智能分析暂不可用，本次发送完整统计报表。".strip()
        period = delivery["report_date"]
        if delivery.get("query_start") and delivery.get("query_end"):
            start = datetime.fromisoformat(delivery["query_start"])
            end = datetime.fromisoformat(delivery["query_end"])
            period = f"{start:%Y-%m-%d %H:%M} 至 {end:%Y-%m-%d %H:%M}"

        report = None
        if report_path is not None:
            try:
                report = self.pdf_service.render_email(report_path, source_hash=delivery.get("sha256"))
            except PdfRenderError as exc:
                if attachment is None or delivery.get("attempt_count", 0) < delivery.get("max_attempts", 1):
                    raise EmailDeliveryFailure("邮件正文生成失败，尚未提交 SMTP") from exc
                intro = f"{intro}\n报表图片生成失败，请打开随信附上的完整 HTML 报表。".strip()
        message.set_content((intro + "\n\n" if intro else "") + "\n".join([
            f"报表：{delivery['schedule_name']}", f"报表期间：{period}",
            f"生成时间：{delivery.get('generated_at') or '--'}", "",
            "本邮件由切割生产智能产报系统自动发送。",
        ]))
        if report is not None:
            html = report.html
            if intro:
                before, body, tail = html.partition("<body")
                body_attrs, closer, content = tail.partition(">")
                escaped_intro = escape(intro).replace("\n", "<br>")
                banner = ('<div style="max-width:1080px;margin:0 auto;padding:16px;'
                          'overflow-wrap:anywhere;font:15px/1.6 sans-serif;">'
                          f'{escaped_intro}</div>')
                html = before + body + body_attrs + closer + banner + content if closer else banner + html
            message.add_alternative(html, subtype="html")
            html_part = message.get_payload(-1)
            if not isinstance(html_part, EmailMessage):
                raise EmailDeliveryFailure("邮件 HTML 正文缺失")
            for cid, content in report.images.items():
                html_part.add_related(content, maintype="image", subtype="png", cid=f"<{cid}>", disposition="inline")
        if attachment is not None:
            message.add_attachment(attachment, maintype="text", subtype="html", filename=delivery["filename"])

        failure: Exception | None = None
        submitted = False
        refused = None
        deadline = monotonic() + settings.smtp_timeout

        def prepare_socket(client, *, required: bool) -> None:
            remaining = deadline - monotonic()
            socket = getattr(client, "sock", None)
            if socket is not None and hasattr(socket, "settimeout"):
                socket.settimeout(max(0.001, min(settings.smtp_timeout, remaining)))
            if required and remaining <= 0:
                raise TimeoutError("SMTP 单次发送超过总时限")

        try:
            if settings.smtp_use_ssl:
                relay = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port,
                                         timeout=settings.smtp_timeout, context=ssl.create_default_context())
            else:
                relay = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout)
            with relay as client:
                try:
                    prepare_socket(client, required=True)
                    if not settings.smtp_use_ssl and settings.smtp_use_tls:
                        client.starttls(context=ssl.create_default_context())
                        prepare_socket(client, required=True)
                    if settings.smtp_username:
                        client.login(settings.smtp_username, settings.smtp_password)
                        prepare_socket(client, required=True)
                    data = getattr(client, "data", None)
                    if callable(data):
                        def submit_data(*args, **kwargs):
                            nonlocal submitted
                            prepare_socket(client, required=True)
                            submitted = True
                            return data(*args, **kwargs)

                        setattr(client, "data", submit_data)
                    else:
                        submitted = True
                    refused = client.send_message(message, to_addrs=recipients) or {}
                    submitted = True
                except smtplib.SMTPRecipientsRefused as exc:
                    refused = exc.recipients
                    # A 421 during RCPT aborts the envelope. No address has received DATA.
                    aborted = not submitted and any(reply[0] == 421 for reply in refused.values())
                    if not refused or not set(refused).issubset(recipients) or (
                            set(refused) != set(recipients) and not aborted):
                        refused = None
                        failure = EmailDeliveryUnknown("SMTP 拒收结果不完整")
                        raise failure from exc
                except (OSError, ValueError) as exc:
                    # SMTPException and TLS/transport errors derive from OSError.
                    failure = exc
                    raise
                finally:
                    # Bound QUIT as well, without changing an already-known
                    # accepted/refused result into an artificial failure.
                    prepare_socket(client, required=False)
        except (OSError, ValueError, EmailDeliveryUnknown) as exit_error:
            # A failing QUIT must never replace the original submission result.
            if refused is None:
                exc = failure if failure is not None else exit_error
                if isinstance(exc, EmailDeliveryUnknown):
                    raise exc
                if isinstance(exc, smtplib.SMTPResponseException) and 500 <= exc.smtp_code < 600:
                    raise EmailPermanentFailure(f"SMTP {exc.smtp_code} 永久拒绝，已停止自动重试") from exc
                if not submitted or (
                    isinstance(exc, smtplib.SMTPResponseException)
                    and 400 <= exc.smtp_code < 500
                ) or isinstance(exc, smtplib.SMTPNotSupportedError):
                    raise EmailDeliveryFailure("SMTP 明确失败，尚未接受邮件") from exc
                raise EmailDeliveryUnknown("SMTP 接受结果未知，请按 Message-ID 核对服务器记录") from exc
        if refused:
            if not set(refused).issubset(recipients):
                raise EmailDeliveryUnknown("SMTP 拒收结果与本次收件人不一致")
            raise EmailRecipientsRefused(refused, message_id, submitted=submitted)
        return message_id
