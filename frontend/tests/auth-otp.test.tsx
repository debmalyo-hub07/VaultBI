import { act, fireEvent, render, screen } from "@testing-library/react";
import Verify from "@/app/(auth)/verify-otp/page";
import { address, auth, bodies, button, fill, queue, reply, request, response, router } from "./auth-fixtures";

jest.mock("next/navigation", () => ({
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
jest.mock("@/components/theme-provider", () => ({ useTheme: () => ({ theme: "dark" }) }));

const verify = auth + "verify-otp";
const resend = auth + "resend-otp";
const digit = (i: number) => screen.getByLabelText("Verification digit " + i);
function paste(text: string) {
  fireEvent.paste(digit(1), { clipboardData: { getData: () => text } });
}

beforeEach(() => history.replaceState(null, "", "/verify-otp?ref=example"));

it("supports keyboard navigation, numeric autofill and partial paste", () => {
  render(<Verify />);
  expect(digit(1)).toHaveFocus();
  expect(digit(1)).toHaveAttribute("autocomplete", "one-time-code");
  fireEvent.change(digit(1), { target: { value: "x" } });
  expect(digit(1)).toHaveValue("");
  paste("1a-2");
  expect(digit(3)).toHaveFocus();
  fireEvent.keyDown(digit(3), { key: "Backspace" });
  expect(digit(2)).toHaveFocus();
  fireEvent.keyDown(digit(2), { key: "ArrowLeft" });
  expect(digit(1)).toHaveFocus();
  fireEvent.keyDown(digit(1), { key: "ArrowRight" });
  expect(digit(2)).toHaveFocus();
  fireEvent.change(digit(1), { target: { value: "012345" } });
  expect(digit(1)).toHaveValue("0");
  expect(digit(6)).toHaveValue("5");
});

it("preserves later digits on deletion and submits the repaired code only", async () => {
  render(<Verify />);
  paste("123-456");
  fireEvent.change(digit(3), { target: { value: "" } });
  expect(digit(4)).toHaveValue("4");
  expect(digit(6)).toHaveValue("6");
  fireEvent.click(button("Verify Account"));
  expect(screen.getByRole("alert")).toHaveTextContent("complete");
  expect(digit(3)).toHaveAttribute("aria-invalid", "true");
  expect(request).not.toHaveBeenCalled();
  fireEvent.change(digit(3), { target: { value: "9" } });
  expect(screen.queryByRole("alert")).toBeNull();
  reply(verify, { detail: "Code expired" }, 400);
  fireEvent.click(button("Verify Account"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Code expired");
  expect(bodies(verify)).toEqual([{ verification_ref: "example", otp_code: "129456" }]);
  expect(router.replace).not.toHaveBeenCalled();
});

it("blocks verification during resend, discards the superseded code and enforces the cooldown", async () => {
  jest.useFakeTimers();
  let finish!: (result: unknown) => void;
  queue(resend, () => new Promise(resolve => { finish = resolve; }));
  render(<Verify />);
  paste("123456");
  fireEvent.click(button("Resend Code"));
  expect(button("Verify Account")).toBeDisabled();
  expect(digit(1)).toBeDisabled();
  expect(button(/Enter account email/)).toBeDisabled();
  await act(async () => finish(response({ otp_delivery: "brevo" })));
  expect(bodies(resend)).toEqual([{ verification_ref: "example" }]);
  expect(screen.getByRole("status")).toHaveTextContent("fresh");
  expect(digit(1)).toHaveValue("");
  expect(digit(6)).toHaveValue("");
  expect(button("Resend in 60s")).toBeDisabled();
  for (let i = 0; i < 60; i++) await act(async () => { await jest.advanceTimersByTimeAsync(1000); });
  expect(button("Resend Code")).toBeEnabled();
  expect(request).toHaveBeenCalledTimes(1);
});

it("handles a server cooldown without claiming delivery", async () => {
  reply(resend, { detail: "Please wait 15s" }, 429);
  render(<Verify />);
  fireEvent.click(button("Resend Code"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Please wait 15s");
  expect(screen.queryByRole("status")).toBeNull();
});

it("locks resend while verifying and replaces the verification page after success", async () => {
  jest.useFakeTimers();
  let finish!: (result: unknown) => void;
  queue(verify, () => new Promise(resolve => { finish = resolve; }));
  render(<Verify />);
  paste("012345");
  fireEvent.click(button("Verify Account"));
  expect(button("Resend Code")).toBeDisabled();
  await act(async () => finish(response({ status: "verified" })));
  expect(screen.getByRole("status")).toHaveTextContent("Email verified");
  expect(button("Verify Account")).toBeDisabled();
  expect(button("Resend Code")).toBeDisabled();
  await act(async () => { await jest.advanceTimersByTimeAsync(900); });
  expect(router.replace).toHaveBeenCalledWith("/pending");
});

it("cancels a pending redirect if the user leaves after verification", async () => {
  jest.useFakeTimers();
  reply(verify, { status: "verified" });
  const view = render(<Verify />);
  paste("012345");
  await act(async () => { fireEvent.click(button("Verify Account")); });
  view.unmount();
  await act(async () => { await jest.advanceTimersByTimeAsync(1000); });
  expect(router.replace).not.toHaveBeenCalled();
});

it("clears the old identity's digits when switching to manual email and validates resend", async () => {
  const view = render(<Verify />);
  paste("123456");
  fireEvent.click(button(/Enter account email/));
  expect(router.replace).toHaveBeenCalledWith("/verify-otp");
  history.replaceState(null, "", "/verify-otp");
  view.rerender(<Verify />);
  expect(digit(1)).toHaveValue("");
  fill("Account Email", "bad");
  fireEvent.click(button("Resend Code"));
  expect(request).not.toHaveBeenCalled();
  fill("Account Email", address);
  reply(resend, { status: "requested" });
  fireEvent.click(button("Resend Code"));
  expect(await screen.findByRole("status")).toHaveTextContent("If this address needs verification");
  expect(bodies(resend)).toEqual([{ email: address }]);
  paste("123456");
  fill("Account Email", "other@example.test");
  expect(digit(1)).toHaveValue("");
  expect(screen.queryByRole("status")).toBeNull();
});

it("shows rejection of an invalidated code and accepts a new code for the same email", async () => {
  history.replaceState(null, "", "/verify-otp");
  render(<Verify />);
  fill("Account Email", address);
  reply(verify, { detail: "Invalid code" }, 400);
  reply(verify, { status: "verified" });
  paste("123456");
  fireEvent.click(button("Verify Account"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Invalid code");
  paste("654321");
  fireEvent.click(button("Verify Account"));
  expect(await screen.findByRole("status")).toHaveTextContent("Email verified");
  expect(bodies(verify)).toEqual(["123456", "654321"].map(otp_code => ({ email: address, otp_code })));
});
