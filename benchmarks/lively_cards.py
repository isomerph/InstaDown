"""Paint cost of 300 queue cards with Lively motion off and on (the budget for smooth 60 fps is about 16 ms a frame).

python benchmarks/lively_cards.py        # offscreen; prints milliseconds per full repaint and per hovered card
"""

import os
import statistics
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

from ui.queue_view.lists_queue_cards import QueueItemCard  # noqa: E402
from ui.toolkit import motion  # noqa: E402


def main() -> int:
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.resize(900, 700)
    lay = QVBoxLayout(host)
    cards = []
    for i in range(300):
        card = QueueItemCard(f"id{i}")
        card.update_from_item(
            {"status": "Downloading" if i % 3 == 0 else "Queued", "title": f"Video number {i}", "progress": i % 100}
        )
        lay.addWidget(card)
        cards.append(card)
    host.show()
    app.processEvents()
    for lively in (False, True):
        motion.set_lively(lively)
        times = []
        for _ in range(5):
            start = time.perf_counter()
            host.grab()
            times.append((time.perf_counter() - start) * 1000)
        hover = []
        for card in cards[:30]:
            start = time.perf_counter()
            app.sendEvent(card, QEvent(QEvent.Type.Enter))
            for _ in range(5):
                app.processEvents()
            card.grab()
            hover.append((time.perf_counter() - start) * 1000)
        print(
            f"lively={lively}: full repaint of 300 cards {statistics.median(times):.1f} ms; one hovered card {statistics.median(hover):.1f} ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
