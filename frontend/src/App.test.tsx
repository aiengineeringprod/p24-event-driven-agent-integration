/** @vitest-environment jsdom */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import App from "./App";

afterEach(cleanup);

test("renders the connection form and final knowledge menu without a missing icon crash", () => {
  render(<App />);
  expect(screen.getByLabelText("API key")).toBeTruthy();
  expect(screen.getByRole("button", { name: "API Explorer" })).toBeTruthy();
});
