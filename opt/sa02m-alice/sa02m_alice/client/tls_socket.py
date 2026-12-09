"""Coordinate Engine.IO's reader and writer on one verified TLS connection."""
import errno
import selectors
import ssl
import threading
import time


class WebSocketTLSSocket(ssl.SSLSocket):
    """One OpenSSL call at a time, with network readiness awaited outside the lock."""

    def __new__(cls, *args, **kwargs):
        sock = super().__new__(cls, *args, **kwargs)
        sock._io_lock = threading.RLock()
        return sock

    def settimeout(self, timeout):
        with self._io_lock:
            super().settimeout(timeout)

    def gettimeout(self):
        with self._io_lock:
            return super().gettimeout()

    def _io(self, operation, *args):
        timeout = self.gettimeout()
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._io_lock:
                previous = super().gettimeout()
                super().settimeout(0)
                try:
                    return operation(*args)
                except ssl.SSLWantReadError:
                    if timeout == 0:
                        raise
                    interest = selectors.EVENT_READ
                except ssl.SSLWantWriteError:
                    if timeout == 0:
                        raise
                    interest = selectors.EVENT_WRITE
                finally:
                    if self.fileno() >= 0:
                        super().settimeout(previous)
            # Poll outside the lock so outbound commands and pongs can pass a
            # quiet reader. Retry OpenSSL even without a new OS event: another
            # operation may have drained TLS records into its plaintext buffer.
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise TimeoutError("TLS socket operation timed out")
            with selectors.DefaultSelector() as ready:
                with self._io_lock:
                    if self.fileno() < 0:
                        raise OSError(errno.EBADF, "TLS socket is closed")
                    ready.register(self, interest)
                ready.select(0.25 if remaining is None else min(0.25, remaining))

    def recv(self, buflen=1024, flags=0):
        return self._io(super().recv, buflen, flags)

    def send(self, data, flags=0):
        return self._io(super().send, data, flags)

    def shutdown(self, how):
        with self._io_lock:
            super().shutdown(how)

    def close(self):
        with self._io_lock:
            super().close()
