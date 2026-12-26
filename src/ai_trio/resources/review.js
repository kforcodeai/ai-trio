// Opened on demand by a shortcut or the palette. No edits to the active layout.
import { View, div } from "gpui-kit";
import { checking, closeOverlay, exec, focused, notify, props } from "herdr";

export default class Review extends View {
  init(_props, cx) {
    if (checking()) return;
    const terminal = focused()?.terminal;
    const overlay = props().overlay;
    cx.spawn(async () => {
      try {
        if (!terminal || terminal.includes("/")) throw new Error("Focus a local trio pane.");
        const args = __ARGV__;
        const result = await exec("/usr/bin/env", [...args, "--terminal", terminal]);
        if (result.code !== 0) throw new Error(result.stderr.trim() || "Review failed.");
        notify({ title: "AI Trio", body: result.stdout.trim(), timeout: 3000 });
      } catch (error) {
        notify({ title: "AI Trio", body: String(error.message ?? error), level: "warning" });
      } finally {
        closeOverlay(overlay);
      }
    });
  }
  render() {
    return div().p(12).child("Opening review…");
  }
}
