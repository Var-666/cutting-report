"""Explicit PostgreSQL schema/status and stopped-Consumer maintenance."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from app.runtime.command_configuration import verified_command
from app.runtime.configuration_operations import process_deployment
from app.database.postgres import PostgresDatabase
from app.database.postgres_migrations import VERSIONS, apply_migrations, prepare_consumers, validate_maintenance_schema, MigrationError


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__,
        epilog='配置维护帮助：config-capture、config-precheck、config-init、config-migrate、config-rollback --help')
    config_action = bool(argv and argv[0].startswith('config-'))
    if config_action:
        sys.path.insert(0, str(ROOT / 'scripts'))
        from configuration_maintenance import add_commands, run

        add_commands(parser.add_subparsers(dest='action', required=True))
    else:
        parser.add_argument('action', choices=('schema', 'status', 'readiness', 'prepare-consumers'))
        parser.add_argument('--include-business-configuration', action='store_true',
                            help='停机升级至 020，自 017 或更早版本升级将永久删除系统运维事件和采样记录')
        parser.add_argument('--confirm-stopped', action='store_true')
    args = parser.parse_args(argv)
    if not config_action and (args.include_business_configuration or args.confirm_stopped):
        if args.action != 'schema' or not (args.include_business_configuration and args.confirm_stopped):
            parser.error('仅 schema 同时显式指定 --include-business-configuration 和 --confirm-stopped 时应用 020')
    try:
        if args.action == 'config-capture':
            print(json.dumps(run(args), ensure_ascii=False))
            return 0
        deployment = process_deployment()
        if args.action == 'readiness':
            with verified_command(deployment) as (_, snapshot):
                print(json.dumps({'schema': VERSIONS[-1], 'revision': snapshot.revision}))
            return 0
        if args.action != 'status' and deployment.postgres_user != 'cutting_migrator':
            raise MigrationError('维护必须显式使用cutting_migrator，不能使用正式运行账号')
        if config_action:
            print(json.dumps(run(args, deployment), ensure_ascii=False))
            return 0
        with PostgresDatabase(deployment) as database:
            if args.action == 'prepare-consumers':
                print(json.dumps({'consumer_cutover': prepare_consumers(database)}, ensure_ascii=False))
            else:
                if args.action == 'schema':
                    grants = (ROOT / 'scripts/postgres/grant_runtime.sql').read_text()
                    with database.connect() as connection:
                        result = apply_migrations(connection, include_business_configuration=args.include_business_configuration,
                                                  require_stopped=args.include_business_configuration)
                        connection.execute(grants.replace('BEGIN;', '').replace('COMMIT;', ''), prepare=False)
                else:
                    with database.connect() as connection:
                        result = validate_maintenance_schema(connection)
                print(json.dumps({'postgres_versions': result}, ensure_ascii=False, indent=2))
        return 0
    except MigrationError as exc:
        print(f'维护拒绝：{exc}', file=sys.stderr)
    except Exception as exc:
        # Driver messages may contain host, SQL values or credentials.
        print(f'维护失败（{type(exc).__name__}）；未标记成功，请核对连接、权限及备份。', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
