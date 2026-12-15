import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConsentDialog } from "@/components/features/consent-dialog";

describe("Explicit External Processing Consent Gate", () => {
  it("never pre-checks consent and disables accept until explicit user acknowledgment", () => {
    const onAccept = vi.fn();
    const onDecline = vi.fn();
    const onClose = vi.fn();

    render(
      <ConsentDialog
        open={true}
        onAccept={onAccept}
        onUseRetrievalOnly={onDecline}
        onClose={onClose}
      />,
    );

    const checkbox = screen.getByRole("checkbox");
    const acceptBtn = screen.getByRole("button", { name: /Accept & Enable AI Chat/i });
    const declineBtn = screen.getByRole("button", { name: /Decline — Use Retrieval-Only Search/i });

    expect(checkbox).not.toBeChecked();
    expect(acceptBtn).toBeDisabled();

    fireEvent.click(checkbox);
    expect(acceptBtn).toBeEnabled();

    fireEvent.click(acceptBtn);
    expect(onAccept).toHaveBeenCalledTimes(1);

    fireEvent.click(declineBtn);
    expect(onDecline).toHaveBeenCalledTimes(1);
  });
});
