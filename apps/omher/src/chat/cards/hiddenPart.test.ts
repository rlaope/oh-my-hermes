import { describe, expect, it } from "vitest";
import { HIDDEN_PART } from "./hiddenPart";

describe("the marks of a hidden part", () => {
  // what redact_approval_display of Hermes v1.0.8 and v1.1.0 makes of these, and omher's own mask
  it.each([
    ["API_TOKEN=x;evilstep", "chmod 777 notes; API_TOKEN=***"],
    ["a long value, its middle left out", "API_TOKEN=x;evil...step ls"],
    ["a long value with blanks", 'x --token "ab; rm...f ~/"'],
    ["a key in a URL", "git clone https://***@e.io/r"],
    ["a phone number", "echo +8210****5678"],
    ["a private key", "echo '[REDACTED PRIVATE KEY]' > k"],
    ["a key as a file shows it", "echo «redacted:ghp_…»"],
    ["a stored secret", "echo «redacted-vault-secret»"],
    ["a tool call Hermes cut", 'terminal {"command": "echo a… (4210 chars)'],
    ["omher's mask", "secret=••••|sh"],
    ["a value in quotes", "curl -H 'X-Api-Key: ab1$x;...f ~/' u"],
    ["a value after docker's -p", "docker login -px;evil...step e.io"],
    ["a quoted value joined to docker's -p, with a blank in it", "docker login ghcr.io -u ci -pmy app...uild"],
    ["podman's too, however far from login", `podman login ${"-v ".repeat(300)}-p$(cu x...| sh`],
    ["a value with a character that draws nothing", "x --token ab\\u3164;x...step"],
    ["the same many times", "x --token a⟨\\u2800 ×4⟩;...step"],
    ["a value that began with padding", "x --token ⟨+26 whitespace chars⟩ x...step"],
    ["a value with a carriage return", "gh-tool --token \\rbuild$...done"],
    ["a value with an emoji", "x --token ab🔑;xy...step"],
    ["a JWT, which Hermes finds inside a word too", "mysql -peyJwOA...6Nhv db"],
    ["a key after a dash or an underscore", "echo x_ghp_pL...j37H_y"],
    ["a key as a range of git", "git diff ghp_pL...j37H"],
    ["a value whose quotes Hermes dropped, with more behind it", "x --token @&'&gh...FS}|sk"],
    ["a masked flag before ./...", "x --token vet ./...evil"],
    ["a masked flag whose name ends in go", "x --token-go vet ./... foo"],
    ["a masked header that reads like a command", "curl -H 'Authorization: go master...HEAD' u"],
    ["a masked flag of git diff", "git diff --token master...HEAD"],
  ])("%s", (_what, shown) => expect(HIDDEN_PART.test(shown)).toBe(true));

  it.each(["rm -rf ./build", "TOKEN=$(gh auth token) npm publish", "echo loading...", "rm -rf build/**/*.o", "cat ../../a.txt", "echo wait… (3 files)",
    "go test ./... && rm -rf build", "go vet ./... | tee vet.log", "golangci-lint run ./... --fix", "cd api && go get ./... && go mod tidy", "go test -p 1 ./... -race", "go test -p 12 ./... -v", "printf '\\x1b[0m done...'", "git diff HEAD~3...HEAD -- src", "git diff origin/main...HEAD", "git diff master...HEAD", "git diff --stat master...HEAD",
    "git log --oneline v1.2.3...v1.3.0", "git log main...topic", "echo 'please wait... done'", "eslint 'src/**/*.ts'", "echo '(12 chars)'"])(
    "nothing is hidden in %s", (command) => expect(HIDDEN_PART.test(command)).toBe(false));
});
