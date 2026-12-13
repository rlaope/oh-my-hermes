import type { Page } from "@playwright/test";

export type Fakes = { deny?: boolean; noApi?: boolean; silent?: boolean; playMs?: number; pcm?: boolean };

/** The page's recording and playback, faked: what was opened, stopped and played is counted on `window.__voice`. */
export async function fakeVoice(page: Page, opts: Fakes = {}) {
  await page.addInitScript((o: Fakes) => {
    const w = window as unknown as Record<string, any>;
    const v = (w.__voice = { opened: 0, live: 0, recorders: 0, types: [] as string[], plays: [] as string[], pauses: 0 });
    if (o.noApi) {
      Object.defineProperty(navigator, "mediaDevices", { value: undefined, configurable: true });
      w.MediaRecorder = undefined;
    } else {
      class Track {
        stopped = false;
        stop() {
          if (this.stopped) return;
          this.stopped = true;
          v.live -= 1;
        }
      }
      class Stream {
        tracks = [new Track()];
        constructor() {
          v.live += 1;
        }
        getTracks() {
          return this.tracks;
        }
      }
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: {
          getUserMedia: async () => {
            v.opened += 1;
            if (o.deny) throw new DOMException("Permission denied", "NotAllowedError");
            if (o.pcm) {
              // A browser-generated silent track exercises Web Audio without a recording device.
              const context = new AudioContext();
              const stream = context.createMediaStreamDestination().stream;
              const track = stream.getAudioTracks()[0];
              const stop = track.stop.bind(track);
              v.live += 1;
              track.stop = () => {
                if (track.readyState === "ended") return;
                stop();
                v.live -= 1;
                void context.close();
              };
              return stream;
            }
            return new Stream();
          },
        },
      });
      class Recorder {
        static isTypeSupported(t: string) {
          return t === "audio/mp4"; // as WKWebView answers
        }
        state = "inactive";
        mimeType: string;
        ondataavailable: ((e: { data: Blob }) => void) | null = null;
        onstop: (() => void) | null = null;
        onerror: ((e: Event) => void) | null = null;
        constructor(_s: unknown, opt?: { mimeType?: string }) {
          this.mimeType = opt?.mimeType ?? "";
          v.recorders += 1;
          v.types.push(this.mimeType);
        }
        id = v.recorders;
        start() {
          this.state = "recording";
        }
        stop() {
          if (this.state === "inactive") return;
          this.state = "inactive";
          // like a real recorder, only its first bytes carry the file's header: a slice is a whole file only when
          // it comes from a recorder of its own
          setTimeout(() => {
            this.ondataavailable?.({ data: new Blob(o.silent ? [] : [`HDR${this.id}|fake audio bytes`], { type: this.mimeType }) });
            this.onstop?.();
          }, 10);
        }
      }
      w.MediaRecorder = Recorder;
    }
    // playback makes no sound: play() only records what it was asked to play and ends after playMs unless paused
    const halted = new WeakSet<HTMLMediaElement>();
    HTMLMediaElement.prototype.play = function (this: HTMLMediaElement) {
      v.plays.push(this.src);
      setTimeout(() => {
        if (!halted.has(this)) this.dispatchEvent(new Event("ended"));
      }, o.playMs ?? 120);
      return Promise.resolve();
    };
    HTMLMediaElement.prototype.pause = function (this: HTMLMediaElement) {
      halted.add(this);
      v.pauses += 1;
    };
  }, opts);
}

export const voiceState = (page: Page) => page.evaluate(() => (window as unknown as { __voice: Record<string, any> }).__voice);
