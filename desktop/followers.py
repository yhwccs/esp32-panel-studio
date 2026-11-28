"""Independent page uploads for connected screens that are not receiving controls."""
import threading
import time

from .transport import PanelLink


class Follower(threading.Thread):
    def __init__(self, board_id, send_once):
        super().__init__(name=f"panel-data-{board_id}", daemon=True)
        self.board_id = board_id
        self.send_once = send_once
        self.stopping = threading.Event()
        self.observation = (None, None)

    def run(self):
        link = PanelLink()
        last_seen = None
        try:
            while not self.stopping.is_set():
                mode, delay = self.send_once(self.board_id, link)
                if mode:
                    last_seen = time.time()
                self.observation = mode, last_seen
                self.stopping.wait(delay)
        finally:
            try:
                link.close()
            finally:
                self.observation = None, last_seen


class FollowerPool:
    def __init__(self, send_once):
        self.send_once = send_once
        self.workers = {}
        self.lock = threading.Lock()
        self.closed = False

    def reconcile(self, wanted):
        # Called while Studio has a consistent view of the selected device.
        # The manager never waits for a network operation under either lock.
        with self.lock:
            if self.closed:
                return
            for board_id, worker in list(self.workers.items()):
                if not worker.is_alive():
                    del self.workers[board_id]
                elif board_id not in wanted:
                    worker.stopping.set()
            for board_id in wanted.difference(self.workers):
                worker = Follower(board_id, self.send_once)
                self.workers[board_id] = worker
                worker.start()

    def release(self, board_id):
        """Finish any in-flight page write and close its port before a promotion."""
        with self.lock:
            worker = self.workers.get(board_id)
            if worker:
                worker.stopping.set()
        if worker:
            worker.join()

    def status(self, board_id):
        with self.lock:
            worker = self.workers.get(board_id)
            mode, last_seen = worker.observation if worker else (None, None)
        connected = bool(mode and time.time() - last_seen < 8)
        return {"connected": connected, "mode": mode if connected else None, "lastProbeAt": last_seen}

    def close(self):
        with self.lock:
            self.closed = True
            workers = list(self.workers.values())
            for worker in workers:
                worker.stopping.set()
        for worker in workers:
            worker.join()
