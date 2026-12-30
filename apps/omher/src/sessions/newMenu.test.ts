// Unit tests for shared new-session launcher state across sidebar tabs (#4358).
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  closeNewSessionMenu,
  getNewSessionMenuState,
  isNewSessionMenuOpen,
  onCloseNewSessionMenu,
  onOpenNewSessionMenu,
  openNewSessionMenu,
  subscribeNewSessionMenu,
  toggleNewSessionMenu,
} from "./newMenu";

afterEach(() => {
  closeNewSessionMenu();
  vi.unstubAllGlobals();
});

describe("newMenu shared state", () => {
  it("opens with undefined, string folder, and options object", () => {
    openNewSessionMenu();
    expect(isNewSessionMenuOpen()).toBe(true);
    expect(getNewSessionMenuState()).toMatchObject({ open: true, folder: undefined, device: undefined });
    const seq1 = getNewSessionMenuState().seq;

    openNewSessionMenu("/w/alpha");
    expect(getNewSessionMenuState()).toMatchObject({ open: true, folder: "/w/alpha", device: undefined });
    expect(getNewSessionMenuState().seq).toBe(seq1 + 1);

    const trigger = { nodeType: 1 } as unknown as HTMLElement;
    openNewSessionMenu({ folder: "/w/beta", device: "mini", trigger });
    expect(getNewSessionMenuState()).toMatchObject({ open: true, folder: "/w/beta", device: "mini", trigger });
    expect(getNewSessionMenuState().seq).toBe(seq1 + 2);
  });

  it("keeps seq and trigger stable when openNewSessionMenu is repeated with identical options", () => {
    const firstTrigger = { id: "btn-1" } as unknown as HTMLElement;
    const changes = vi.fn();
    const unsub = subscribeNewSessionMenu(changes);

    openNewSessionMenu({ trigger: firstTrigger });
    const before = getNewSessionMenuState();
    expect(changes).toHaveBeenCalledTimes(1);

    // Repeating with no trigger preserves the original trigger and does not bump seq or notify subscribers.
    openNewSessionMenu();
    expect(getNewSessionMenuState()).toBe(before);
    expect(changes).toHaveBeenCalledTimes(1);

    // Changing folder/device while open bumps seq while preserving prior trigger when none is passed.
    openNewSessionMenu({ folder: "/w/next" });
    expect(getNewSessionMenuState().seq).toBe(before.seq + 1);
    expect(getNewSessionMenuState().folder).toBe("/w/next");
    expect(getNewSessionMenuState().trigger).toBe(firstTrigger);
    expect(changes).toHaveBeenCalledTimes(2);

    unsub();
  });

  it("closeNewSessionMenu resets state and notifies store and closer listeners", () => {
    const onState = vi.fn();
    const onClose = vi.fn();
    const unsubState = subscribeNewSessionMenu(onState);
    const unsubClose = onCloseNewSessionMenu(onClose);

    openNewSessionMenu({ folder: "/w/alpha", device: "mini" });
    onState.mockClear();

    closeNewSessionMenu();
    expect(isNewSessionMenuOpen()).toBe(false);
    expect(getNewSessionMenuState()).toMatchObject({ open: false, folder: undefined, device: undefined, trigger: null });
    expect(onState).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);

    // Closing again when already closed does not spuriously emit state updates.
    closeNewSessionMenu();
    expect(onState).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(2);

    unsubState();
    unsubClose();
  });

  it("toggleNewSessionMenu toggles open and closed cleanly", () => {
    const trigger = { id: "spaces-plus" } as unknown as HTMLElement;
    toggleNewSessionMenu({ trigger });
    expect(getNewSessionMenuState()).toMatchObject({ open: true, trigger });

    toggleNewSessionMenu({ trigger });
    expect(getNewSessionMenuState()).toMatchObject({ open: false, trigger: null });
  });

  it("supports legacy opener/closer subscriptions without duplicate calls after unsubscribe", () => {
    const opened = vi.fn();
    const closed = vi.fn();
    const unsubOpen = onOpenNewSessionMenu(opened);
    const unsubClose = onCloseNewSessionMenu(closed);

    openNewSessionMenu("/w/one");
    expect(opened).toHaveBeenCalledTimes(1);
    expect(opened).toHaveBeenCalledWith({ folder: "/w/one" });

    unsubOpen();
    openNewSessionMenu("/w/two");
    expect(opened).toHaveBeenCalledTimes(1);

    closeNewSessionMenu();
    expect(closed).toHaveBeenCalledTimes(1);

    unsubClose();
    closeNewSessionMenu();
    expect(closed).toHaveBeenCalledTimes(1);
  });
});
