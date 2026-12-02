import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import App from "../App";
import { AuthProvider } from "../context/AuthContext";
import { ThemeProvider } from "../context/ThemeContext";
import { clearTokens } from "../lib/tokenStore";

const { postMock, getMock } = vi.hoisted(() => ({
  postMock: vi.fn(),
  getMock: vi.fn()
}));

vi.mock("../lib/api", () => ({
  default: {
    post: postMock,
    get: getMock
  },
  configureAuthHandlers: vi.fn(),
  extractApiError: (error: unknown) => error instanceof Error ? error.message : "Something went wrong."
}));

function renderApp(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <ThemeProvider>
        <AuthProvider>
          <App />
        </AuthProvider>
      </ThemeProvider>
    </MemoryRouter>
  );
}

describe("password reset deployment availability", () => {
  beforeEach(() => {
    clearTokens();
    window.localStorage.clear();
    window.sessionStorage.clear();
    postMock.mockReset();
    getMock.mockReset();
  });

  it("does not advertise password reset on the login or signup pages", async () => {
    const { unmount } = renderApp("/login");
    expect(await screen.findByText("Welcome back")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Forgot password?" })).not.toBeInTheDocument();

    unmount();
    renderApp("/signup");
    expect(await screen.findByRole("heading", { name: "Create account" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Forgot password?" })).not.toBeInTheDocument();
  });

  it.each(["/verifyEmail", "/otp", "/resetPassword"])("explains password reset is unavailable at %s", async (path) => {
    renderApp(path);

    expect(await screen.findByText("Password reset unavailable")).toBeInTheDocument();
    expect(screen.getByText(/temporarily unavailable/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to sign in" })).toHaveAttribute("href", "/login");
  });
});
