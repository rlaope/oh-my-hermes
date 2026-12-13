import { BridgeClient } from "../lib/bridge";
import type { Bot, HelloResult } from "../lib/protocol";

export interface RemoteProbe {
  hello: HelloResult;
  bots: Bot[];
}

const PROBE_MS = 15_000;

/** The server's `hello` and `bots.list`, read through the URL Check returned (its own bridge, at the end of the link). */
export async function probeRemote(url: string, ms = PROBE_MS): Promise<RemoteProbe> {
  const b = new BridgeClient({ url, maxDelay: 1000 });
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const late = new Promise<never>((_, rej) => {
      timer = setTimeout(() => rej({ kind: "timeout", line: "" }), ms);
    });
    return await Promise.race([
      (async () => {
        await b.connect();
        const [hello, list] = await Promise.all([b.request("hello"), b.request("bots.list")]);
        return { hello, bots: list.bots };
      })(),
      late,
    ]);
  } finally {
    if (timer) clearTimeout(timer);
    b.close();
  }
}
