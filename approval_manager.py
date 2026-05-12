"""Local approval workflow for PUSH and DONT PUSH decisions."""

from __future__ import annotations

import logging
from typing import Tuple


class ApprovalManager:
    """Show the diff on the laptop and wait for a local terminal reply."""

    def request_approval(
        self,
        issue_number: int,
        diff_preview: str,
        test_logs: str = "",
    ) -> Tuple[bool, str]:
        """Print the diff preview and ask the user to type PUSH or DONT PUSH."""

        print("\n" + "=" * 80)
        print(f"Approval required for issue #{issue_number}")
        print("Type PUSH to continue or DONT PUSH to discard.")
        print("=" * 80)
        print("\nDiff preview:\n")
        print(diff_preview if diff_preview.strip() else "<no diff available>")

        if test_logs.strip():
            print("\nTest output:\n")
            print(test_logs)

        try:
            reply = input("\nApproval reply [PUSH/DONT PUSH]: ").strip().upper()
        except KeyboardInterrupt:
            logging.warning("Approval interrupted by user.")
            return False, "Approval interrupted by user"

        if reply == "PUSH":
            return True, "Approval received: PUSH"

        if reply == "DONT PUSH":
            return False, "Approval received: DONT PUSH"

        logging.warning("Unknown approval reply: %s", reply)
        return False, f"Unknown approval reply: {reply}"
