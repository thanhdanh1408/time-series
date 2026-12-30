import queue
import threading
from types import SimpleNamespace

from lab.replay import ReplayController


def test_fast_publisher_waits_for_consumer_capacity():
    work = queue.Queue()
    controller = ReplayController(None, SimpleNamespace(work=work))
    for _ in range(controller.MAX_PENDING):
        work.put(object())
    result = []
    entered = threading.Event()

    def publish():
        entered.set()
        result.append(controller._wait_for_capacity())

    thread = threading.Thread(target=publish)
    thread.start()
    assert entered.wait(1)
    thread.join(.05)
    assert thread.is_alive(), 'Publisher must wait while inference is backed up'
    work.get_nowait()
    work.task_done()
    thread.join(1)
    assert not thread.is_alive()
    assert result == [True]


def test_stopping_replay_unblocks_backpressure():
    work = queue.Queue()
    controller = ReplayController(None, SimpleNamespace(work=work))
    for _ in range(controller.MAX_PENDING):
        work.put(object())
    result = []
    thread = threading.Thread(target=lambda: result.append(controller._wait_for_capacity()))
    thread.start()
    controller.stop()
    thread.join(1)
    assert not thread.is_alive()
    assert result == [False]
