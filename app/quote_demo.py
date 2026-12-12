"""Run a scripted review against a disposable database using only Python."""

from pathlib import Path
from tempfile import TemporaryDirectory

from app.quotes import QuoteConflict, QuoteDesk


def main():
    with TemporaryDirectory() as folder:
        book = QuoteDesk(Path(folder) / "demo.db")
        for order_id, units, decision in (
            ("Q-1", 10, "approved"), ("Q-2", 9, "rejected")
        ):
            quote = book.draft(order_id, "DEMO", "OPS", units)
            print(order_id, quote["draft"]["proposal"])
            print("  before review", quote["status"], "CRM", quote["crm_ref"])
            first = book.decide(order_id, quote["digest"], decision)
            replay = book.decide(order_id, quote["digest"], decision)
            print("  scripted review", first["status"], "CRM", first["crm_ref"])
            print("  identical retry", first == replay)
        try:
            book.decide("Q-2", quote["digest"], "approved")
        except QuoteConflict as exc:
            print("  conflicting decision blocked —", exc)


if __name__ == "__main__":
    main()
