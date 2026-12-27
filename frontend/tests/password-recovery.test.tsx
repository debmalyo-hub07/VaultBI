import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import Recover from "@/app/(auth)/recover/page";
import { PasswordForm } from "@/components/auth/PasswordForm";
import { address, auth, bodies, button, fill, pass, reply } from "./auth-fixtures";

jest.mock("@/components/theme-provider", () => ({ useTheme: () => ({ theme: "dark" }) }));

const path = auth + "recovery";
async function start() {
  render(<Recover />);
  fill("Account email", address);
  reply(path, { status: "requested" }, 202);
  fireEvent.click(button("Send recovery code"));
  await screen.findByLabelText("8-digit recovery code");
  expect(bodies(path)).toEqual([{ email: address }]);
}

it("requests a fresh code and clears the previous entry", async () => {
  await start();
  fill("8-digit recovery code", "01234567");
  reply(path, {}, 202);
  fireEvent.click(button("Resend code"));
  await screen.findByText(/New code requested/);
  expect(screen.getByLabelText("8-digit recovery code")).toHaveValue("");
  fireEvent.click(button("Change email"));
  expect(screen.getByLabelText("Account email")).toHaveValue(address);
});

it("blocks mismatched passwords and confirms recovery without logging in", async () => {
  await start();
  fill("8-digit recovery code", "01234567");
  fill("New password", pass);
  fill("Confirm new password", pass + "x");
  fireEvent.click(button("Reset password"));
  expect(screen.getByRole("alert")).toHaveTextContent("do not match");
  expect(bodies(path + "/confirm")).toEqual([]);
  fill("Confirm new password", pass);
  reply(path + "/confirm", { status: "updated" });
  fireEvent.click(button("Reset password"));
  await screen.findByText("Password updated");
  expect(bodies(path + "/confirm")).toEqual([{ email: address, code: "01234567", new_password: pass }]);
  expect(screen.getByText("Back to sign in")).toHaveAttribute("href", "/login");
});

it.each([false, true])("uses the correct profile endpoint and clears rejected passwords for admin=%s", async admin => {
  const url = (admin ? "/api/admin/auth/admin/" : auth) + "profile/password";
  const success = jest.fn();
  render(<PasswordForm admin={admin} onSuccess={success} />);
  for (const status of [403, 200]) {
    fill("Current password", pass);
    fill("New password", pass + "x");
    fill("Confirm new password", pass + "x");
    reply(url, { detail: "Confirmation failed" }, status);
    fireEvent.click(button("Change password"));
    if (status === 403) {
      await screen.findByRole("alert");
      expect(screen.getByLabelText("Current password")).toHaveValue("");
      expect(success).not.toHaveBeenCalled();
    }
  }
  await waitFor(() => expect(success).toHaveBeenCalledTimes(1));
});
