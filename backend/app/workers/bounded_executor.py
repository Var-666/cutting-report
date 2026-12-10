from concurrent.futures import Future, wait
from contextvars import copy_context
from queue import Queue
from threading import Lock, Thread


class ExecutionQueueFull(RuntimeError):
    pass


class BoundedExecutor:
    """Fixed daemon consumers with bounded admission, including queued work."""
    def __init__(self, workers: int, queue_capacity: int, name: str) -> None:
        self._capacity = workers + queue_capacity
        self._queue = Queue(maxsize=self._capacity)
        self._lock = Lock()
        self._stopped = False
        self._workers = workers
        self._name = name
        self.threads = []
        self._futures = set()

    def submit(self, function, *args) -> Future:
        with self._lock:
            if self._stopped or len(self._futures) >= self._capacity:
                raise ExecutionQueueFull(f"{self._name}执行容量已满")
            while len(self.threads) < self._workers:
                index = len(self.threads)
                thread = Thread(target=self._consume, name=f"{self._name}-{index}", daemon=True)
                thread.start()
                self.threads.append(thread)
            future = Future()
            self._futures.add(future)
            self._queue.put_nowait((future, copy_context(), function, args))
            return future

    def _consume(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            future, context, function, args = item
            try:
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(context.run(function, *args))
                    # Transfer all failures to the waiting Future, as concurrent.futures executors do.
                    except BaseException as exc:  # noqa: BLE001
                        future.set_exception(exc)
            finally:
                with self._lock:
                    self._futures.discard(future)
                self._queue.task_done()

    def stop(self, timeout: float | None = 5) -> bool:
        with self._lock:
            self._stopped = True
            futures = tuple(self._futures)
        _, pending = wait(futures, timeout=timeout)
        def stop_threads() -> None:
            for _ in self.threads:
                self._queue.put(None)
        if pending:
            def drain() -> None:
                wait(pending)
                stop_threads()
            Thread(target=drain, name=f'{self._name}-drain', daemon=True).start()
        else:
            stop_threads()
        return not pending

    def available(self) -> bool:
        with self._lock:
            return not self._stopped and len(self._futures) < self._capacity
