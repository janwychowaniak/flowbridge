"""gunicorn's threaded worker, made safe for slow callers.

gunicorn counts on a buffering proxy in front of it, and FlowBridge has none. So a caller that
connects and says nothing would keep a thread for five seconds, one that stalls in the middle of a
request would keep it until it goes away, and one that does not close its side of a finished
connection would hold up the main loop, and with it every other caller, for two seconds.
"""

import errno
import selectors
import threading
from functools import partial
from typing import Any

from gunicorn.workers import gthread

# The longest pause in the middle of a request, and the longest time to take a response. It is
# shorter than the time that requests get to finish when FlowBridge stops (RUN-6).
CALLER_TIMEOUT = 5.0


class Connection(gthread.TConn):
    """A caller's connection."""

    def init(self) -> None:
        super().init()
        # Every request starts with this call, on a socket that has just been made blocking.
        self.sock.settimeout(CALLER_TIMEOUT)

    def close(self, graceful: bool = False) -> None:
        if graceful:
            # The main loop calls this, and gunicorn waits here for the caller to close its side.
            threading.Thread(target=super().close, args=(True,), daemon=True).start()
        else:
            super().close()


class Worker(gthread.ThreadWorker):
    def accept(self, listener: Any) -> None:
        """Keeps a new connection in the main loop until it brings its first bytes."""
        try:
            sock, address = listener.accept()
        except OSError as error:
            if error.errno in {errno.EAGAIN, errno.ECONNABORTED}:
                return  # the caller has already gone
            raise
        connection = Connection(self.cfg, sock, address, listener.getsockname())
        connection.set_timeout()
        self.nr_conns += 1
        self.pending_conns.append(connection)
        on_readable = partial(self.on_pending_socket_readable, connection)
        self.poller.register(sock, selectors.EVENT_READ, on_readable)

    def _cap_keepalive(self, deadline: float) -> None:
        """Gives idle connections until the deadline when the worker stops, silent ones as well."""
        super()._cap_keepalive(deadline)  # type: ignore[misc]  # the stubs do not know it
        for connection in self.pending_conns:
            connection.timeout = min(connection.timeout or deadline, deadline)
