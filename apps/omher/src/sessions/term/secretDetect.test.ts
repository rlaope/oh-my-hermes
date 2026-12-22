import { describe, expect, it } from "vitest";
import { detectSecretPrompt, detectSecretPromptLine } from "./secretDetect";

describe("multilingual secret prompt detector (rule 96)", () => {
  it("detects English password, sudo, passphrase, OTP, PIN, and token prompts", () => {
    expect(detectSecretPromptLine("[sudo] password for alice: ")?.kind).toBe("password");
    expect(detectSecretPromptLine("Password:")?.kind).toBe("password");
    expect(detectSecretPromptLine("Enter passphrase for key '/home/u/.ssh/id_ed25519': ")?.kind).toBe("passphrase");
    expect(detectSecretPromptLine("Enter verification code: ")?.kind).toBe("otp");
    expect(detectSecretPromptLine("OTP:")?.kind).toBe("otp");
    expect(detectSecretPromptLine("Enter PIN for YubiKey: ")?.kind).toBe("pin");
    expect(detectSecretPromptLine("Enter your API token: ")?.kind).toBe("token");
  });

  it("detects Korean, Japanese, and Chinese password, passphrase, OTP, and PIN prompts", () => {
    expect(detectSecretPromptLine("[sudo] alice의 암호: ")?.kind).toBe("password");
    expect(detectSecretPromptLine("비밀번호를 입력하세요: ")?.kind).toBe("password");
    expect(detectSecretPromptLine("SSH 키 패스프레이즈 입력: ")?.kind).toBe("passphrase");
    expect(detectSecretPromptLine("인증 코드 입력: ")?.kind).toBe("otp");
    expect(detectSecretPromptLine("PIN 번호:")?.kind).toBe("pin");
    expect(detectSecretPromptLine("パスワード:")?.kind).toBe("password");
    expect(detectSecretPromptLine("認証コード：")?.kind).toBe("otp");
    expect(detectSecretPromptLine("请输入密码：")?.kind).toBe("password");
    expect(detectSecretPromptLine("验证码：")?.kind).toBe("otp");
  });

  it("strips ANSI escape codes and ignores code lines or old scrollback lines", () => {
    expect(detectSecretPromptLine("\x1b[1;33mPassword:\x1b[0m ")?.kind).toBe("password");
    expect(detectSecretPromptLine('const password: string = "";')).toBeNull();
    expect(detectSecretPromptLine('"password":')).toBeNull();
    expect(detectSecretPromptLine("Password updated successfully.")).toBeNull();
    // Old scrollback line followed by normal shell prompt must NOT trigger
    expect(detectSecretPrompt(["Password:", "Welcome to server", "user@host:~$ "])).toBeNull();
    // Trailing empty lines below active prompt still match
    expect(detectSecretPrompt(["user@host:~$ sudo ls", "[sudo] password for user:", ""])?.kind).toBe("password");
  });
});

it("leaves ordinary questions, prompts for confirmation, and prose in the terminal", () => {
  for (const text of [
    "Did you forget your password?",
    "Reset password? [y/N]:",
    "Password required for this step?",
    "Does that need an OTP?",
    "비밀번호를 변경할까요?",
    "パスワードを表示しますか？",
    "是否需要输入密码？",
    "Enter password again to delete the key? [y/N]:",
    "Read more about your password:",
  ]) expect(detectSecretPromptLine(text), text).toBeNull();
});
