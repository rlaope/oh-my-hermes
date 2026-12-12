// Hermes v1.0.0 adoption E2E (rules 88, 89, 90):
// 1A: Hermes Cloud auto-discovery in Settings › Remote machines, sidebar & Cmd+T device rail, Wake & Connect
// 1B: Multi-Bot Rooms live member editing preserving prior message history & disabled state while busy
// 1C: Unified live MCP management in AppsPage (live status badges, configured server card, tool probe, Reload MCP)
import { expect, test } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("1A: Hermes Cloud machines auto-discover in Settings, sidebar, and Cmd+T launcher with Wake and Connect", async ({ page }) => {
  await mock("mock.cloud", {
    supported: true,
    accounts: [
      {
        id: "acc-nous",
        email: "dev@example.com",
        name: "Dev",
        org_id: "org-1",
        org_name: "Nous Team",
        state: "ready",
        error: null,
        error_code: null,
        listed_at: Date.now(),
        can_create: true,
        can_connect: true,
        machines: [
          {
            id: "cloud-gpu",
            name: "GPU Cloud Box",
            status: "SLEEPING",
            health: "HEALTHY",
            dashboard_url: "https://gpu.hermes.nousresearch.com",
            gateway_state: "sleeping",
            asleep: true,
            missing: false,
            self: false,
            disconnected: false,
            connection_id: null,
            account_id: "acc-nous",
          },
        ],
      },
    ],
  });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();

  // Sidebar shows the Cloud machine device group when Cloud machines exist
  const cloudGroup = page.getByTestId("term-cloud-group").first();
  await expect(cloudGroup).toBeVisible();
  await expect(cloudGroup).toContainText("GPU Cloud Box");

  // Open Cmd+T launcher and verify Cloud device tab appears in the device rail
  await page.getByTestId("session-new").click();
  await expect(page.getByTestId("session-device-cloud-cloud-gpu")).toBeVisible();
  await page.getByTestId("session-device-cloud-cloud-gpu").click();
  await expect(page.getByTestId("session-cloud-panel-cloud-gpu")).toBeVisible();
  await page.keyboard.press("Escape");

  // Open Settings › General (Remote machines + Hermes Cloud) and verify Hermes Cloud section
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("cloud-machines")).toBeVisible();
  await expect(page.getByTestId("cloud-machine-cloud-gpu")).toHaveAttribute("data-asleep", "true");

  // Wake the sleeping machine, then Connect once running
  await page.getByTestId("cloud-wake-cloud-gpu").click();
  await expect(page.getByTestId("cloud-machine-cloud-gpu")).toHaveAttribute("data-asleep", "false");
  await page.getByTestId("cloud-connect-cloud-gpu").click();
  await expect(page.getByTestId("cloud-machine-cloud-gpu")).toContainText("Connected");
});

test("1B: Multi-Bot Rooms live member editing preserves history and appends system event", async ({ page }) => {
  await mock("mock.roomSeed", {
    room_id: "room-design",
    name: "Design Critique",
    revision: 2,
    members: ["kami", "friren"],
    can_edit_members: true,
    events: [
      {
        seq: 1,
        event_id: "ev-1",
        sender: "user",
        profile: "user",
        kind: "message.user",
        text: "Review the matte token scale",
        created_at: Math.floor(Date.now() / 1000) - 60,
      },
    ],
  });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();

  // Open Rooms page via sidebar room entry
  await expect(page.getByTestId("side-room-room-design")).toBeVisible();
  await page.getByTestId("side-room-room-design").click();

  await expect(page.getByText("Review the matte token scale")).toBeVisible();

  // Open Room Settings popover and add a 3rd bot (default)
  await page.getByTestId("room-settings-btn").click();
  await expect(page.getByTestId("room-members-edit")).toBeVisible();
  await page.getByTestId("room-member-toggle-default").click();
  await page.getByTestId("room-settings-save").click();

  // Prior history is preserved and membership update system pill appears
  await expect(page.getByText("Review the matte token scale")).toBeVisible();
  await expect(page.getByTestId("room-sys-2")).toBeVisible();
});

test("1B-busy: Multi-Bot Rooms disables member toggles while a discussion is active", async ({ page }) => {
  await mock("mock.roomSeed", {
    room_id: "room-busy",
    name: "Busy Room",
    revision: 1,
    driver_status: "working",
    members: ["kami", "friren"],
    can_edit_members: true,
    events: [],
  });

  await page.goto("/");
  await expect(page.getByTestId("side-room-room-busy")).toBeVisible();
  await page.getByTestId("side-room-room-busy").click();
  await page.getByTestId("room-settings-btn").click();
  await expect(page.getByTestId("room-members-edit")).toBeVisible();
  await expect(page.getByTestId("room-member-toggle-default")).toBeDisabled();
});

test("1B-origin: rooms made elsewhere sit under one collapsed sidebar row and carry an elsewhere badge (rule 98)", async ({ page }) => {
  await mock("mock.roomSeed", { room_id: "room-mine", name: "My Room", members: ["kami", "friren"], origin: "omher" });
  await mock("mock.roomSeed", { room_id: "room-script-a", name: "Script A", members: ["kami", "friren"], origin: "elsewhere" });
  await mock("mock.roomSeed", { room_id: "room-script-b", name: "Script B", members: ["kami", "friren"], origin: "elsewhere" });

  await page.goto("/");
  await expect(page.getByTestId("side-room-room-mine")).toBeVisible();
  const group = page.getByTestId("side-rooms-elsewhere");
  await expect(group).toHaveText("Made elsewhere (2)");
  await expect(group).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByTestId("side-room-room-script-a")).toHaveCount(0);

  await group.click();
  await expect(group).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("side-room-room-script-a")).toBeVisible();
  await expect(page.getByTestId("side-room-room-script-b")).toBeVisible();

  await page.getByTestId("side-room-room-script-a").click();
  await expect(page.getByTestId("room-elsewhere-badge")).toHaveText("elsewhere");
  await page.getByTestId("side-room-room-mine").click();
  await expect(page.getByTestId("room-elsewhere-badge")).toHaveCount(0);
});

test("1B-sidebar: searching folded Rooms keeps the matching elsewhere room's actions and selection", async ({ page }) => {
  await mock("mock.roomSeed", { room_id: "room-local", name: "Local Room", origin: "omher" });
  await mock("mock.roomSeed", { room_id: "room-external", name: "External Review", origin: "elsewhere", can_edit_members: true });

  await page.goto("/");
  const rooms = page.getByTestId("side-rooms-toggle");
  await expect(rooms).toHaveAttribute("aria-expanded", "true");
  await rooms.click();
  await expect(rooms).toHaveAttribute("aria-expanded", "false");
  await expect(rooms).toContainText("2");
  await page.reload();
  await expect(rooms).toHaveAttribute("aria-expanded", "false");

  const search = page.getByTestId("bot-search");
  await search.fill("external");
  await expect(rooms).toHaveAttribute("aria-expanded", "true");
  const group = page.getByTestId("side-rooms-elsewhere");
  await expect(group).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("side-room-room-local")).toHaveCount(0);
  const row = page.getByTestId("side-room-room-external");
  await row.click({ button: "right" });
  const rename = page.getByTestId("room-menu-rename");
  const settings = page.getByTestId("room-menu-settings");
  await expect(rename).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(settings).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("room-members-edit")).toBeVisible();
  await expect(row).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("room-elsewhere-badge")).toBeVisible();

  await search.fill("");
  await expect(rooms).toHaveAttribute("aria-expanded", "false");
  await rooms.click();
  await expect(group).toHaveAttribute("aria-expanded", "true");
  await expect(row).toBeVisible();
});

test("1B-origin-none: with no record of made rooms every room lists as before and no group row shows", async ({ page }) => {
  await mock("mock.roomSeed", { room_id: "room-plain", name: "Plain Room", members: ["kami", "friren"] });
  await page.goto("/");
  await expect(page.getByTestId("side-room-room-plain")).toBeVisible();
  await expect(page.getByTestId("side-rooms-elsewhere")).toHaveCount(0);
});

test("1B-cleanup: quiet rooms show days idle and multi-select disband requires confirmation", async ({ page }) => {
  const nowSec = Math.floor(Date.now() / 1000);
  await mock("mock.roomSeed", {
    room_id: "room-active",
    name: "Active Room",
    members: ["kami", "friren"],
    origin: "omher",
    updated_at: nowSec - 3600,
  });
  await mock("mock.roomSeed", {
    room_id: "room-quiet-1",
    name: "Old Triage",
    members: ["kami", "friren"],
    origin: "omher",
    updated_at: nowSec - 10 * 86_400,
  });
  await mock("mock.roomSeed", {
    room_id: "room-quiet-2",
    name: "Old Script Room",
    members: ["kami", "friren"],
    origin: "elsewhere",
    updated_at: nowSec - 15 * 86_400,
  });
  await page.goto("/");

  await expect(page.getByTestId("side-room-room-active")).toBeVisible();
  await expect(page.getByTestId("side-room-quiet-room-active")).toHaveCount(0);
  await expect(page.getByTestId("side-room-quiet-room-quiet-1")).toContainText("10d quiet");

  // Enter multi-select mode and pick all quiet rooms (including the elsewhere one)
  await page.getByTestId("side-rooms-select").click();
  await expect(page.getByTestId("side-rooms-bulk")).toBeVisible();
  await page.getByTestId("side-rooms-pick-quiet").click();
  await expect(page.getByTestId("side-room-pick-room-quiet-1")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("side-room-pick-room-quiet-2")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("side-room-pick-room-active")).toHaveAttribute("aria-checked", "false");

  // Cancelling the confirm dialog disbands nothing; Tab stays trapped inside the modal and Escape closes it
  await page.getByTestId("side-rooms-bulk-disband").click();
  const dlg = page.getByTestId("rooms-bulk-confirm");
  await expect(dlg).toBeVisible();
  await expect(dlg).toContainText("Old Triage");
  await expect(dlg).toContainText("Old Script Room");
  const cancelBtn = page.getByTestId("rooms-bulk-confirm-cancel");
  const okBtn = page.getByTestId("rooms-bulk-confirm-ok");
  await expect(cancelBtn).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(okBtn).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(cancelBtn).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);
  await expect(page.getByTestId("side-room-pick-room-quiet-1")).toBeVisible();

  // Narrowing by search restricts disband to visible rooms only (never hides & disbands off-filter rooms)
  const search = page.getByTestId("bot-search");
  await search.fill("Old Triage");
  await expect(page.getByTestId("side-rooms-bulk-disband")).toContainText("(1)");
  await page.getByTestId("side-rooms-bulk-disband").click();
  await expect(dlg).toBeVisible();
  await expect(dlg).toContainText("Old Triage");
  await expect(dlg).not.toContainText("Old Script Room");
  await page.getByTestId("rooms-bulk-confirm-cancel").click();
  await expect(dlg).toHaveCount(0);
  await search.fill("");

  // Confirming disbands only the two selected rooms and leaves the active room intact
  await page.getByTestId("side-rooms-bulk-disband").click();
  await expect(dlg).toBeVisible();
  await page.getByTestId("rooms-bulk-confirm-ok").click();
  await expect(dlg).toHaveCount(0);
  await expect(page.getByTestId("side-rooms-bulk")).toHaveCount(0);
  await expect(page.getByTestId("side-room-room-active")).toBeVisible();
  await expect(page.getByTestId("side-room-room-quiet-1")).toHaveCount(0);
  await expect(page.getByTestId("side-room-room-quiet-2")).toHaveCount(0);
});

test("1C: Unified live MCP management shows live badges, probes tools with safety hints, and reloads MCP", async ({ page }) => {
  await mock("mock.mcp", {
    supported: true,
    servers: {
      kami: [
        {
          name: "linear",
          transport: "streamable_http",
          tools: 12,
          connected: true,
          disabled: false,
          needs_auth: false,
          status: "connected",
          source: "config",
          plugin: null,
          description: "Linear issue tracker",
          auth: "oauth",
          oauth_tokens_present: true,
          env_keys: [],
        },
        {
          name: "custom-db",
          transport: "stdio",
          tools: 3,
          connected: true,
          disabled: false,
          needs_auth: false,
          status: "connected",
          source: "config",
          plugin: null,
          description: "Local Postgres reader",
          auth: null,
          oauth_tokens_present: null,
          env_keys: ["DATABASE_URL"],
        },
      ],
    },
    probes: {
      "kami:custom-db": {
        ok: true,
        tools: [
          { name: "query_readonly", description: "Run SELECT query", read_only: true, destructive: false },
          { name: "drop_temp_table", description: "Drop scratch table", read_only: false, destructive: true },
        ],
        error: null,
        prompts: 0,
        resources: 1,
        oauth_needed: false,
        oauth_tokens_present: null,
      },
    },
  });

  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("nav-apps").click();
  await expect(page.getByTestId("apps")).toBeVisible();

  // Header Reload MCP button + custom configured MCP section + merged catalog live status badge
  await expect(page.getByTestId("apps-mcp-reload")).toBeVisible();
  await expect(page.getByTestId("apps-sec-live-mcp")).toBeVisible();
  await expect(page.getByTestId("mcp-live-status-linear")).toContainText("12");
  await expect(page.getByTestId("mcp-live-status-custom-db")).toContainText("3");

  // Test server and verify read-only & destructive tool annotation chips
  await page.getByTestId("mcp-test-custom-db").click();
  const probeBox = page.getByTestId("mcp-probe-custom-db");
  await expect(probeBox).toBeVisible();
  await expect(probeBox).toContainText("query_readonly");
  await expect(probeBox).toContainText("read-only");
  await expect(probeBox).toContainText("drop_temp_table");
  await expect(probeBox).toContainText("destructive");

  // Reload MCP triggers reload.mcp and renders status confirmation
  await page.getByTestId("apps-mcp-reload").click();
  await expect(page.getByTestId("apps-mcp-note")).toContainText("2");
});
