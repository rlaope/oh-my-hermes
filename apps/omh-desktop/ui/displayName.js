import { btn, esc, icon } from "./art.js"

const key = profile => "omh.desktop.displayName.v1." + profile
const valid = name => /^[\p{L}\p{N}][\p{L}\p{M}\p{N} ._'’-]*$/u.test(name) && [...name].length <= 32

// Null means the person has never been asked. An empty value is an explicit skip.
export function readName(profile, storage) {
  try {
    const name = storage.getItem(key(profile))
    return name == null ? null : valid(name) ? name : ""
  } catch {
    return ""
  }
}

export function saveName(profile, value, storage) {
  const name = value.normalize("NFC").trim().replace(/ +/g, " ")
  if (name && !valid(name)) throw Error("Use up to 32 letters or numbers, starting with a letter or number.")
  try { storage.setItem(key(profile), name) }
  catch { throw Error("Desktop couldn’t save your name on this device.") }
  return name
}

export function editName(s, modal, first = false) {
  const name = s.displayName || ""
  modal("What should Hermes call you?",
    '<p id="nameHint">Optional for this profile. Desktop includes your name in regular chats sent to your model. ' +
    (name ? 'Removing it stops future notes. Earlier messages stay in chat history.' :
      'You can change it in Settings → General.') + '</p>' +
    '<input type="text" id="displayName" value="' + esc(name) + '" aria-label="Display name" ' +
    'aria-describedby="nameHint" placeholder="Your name" autocomplete="off" maxlength="64" spellcheck="false">' +
    '<div class="row">' + (name ? btn("clearName", "Remove name", "soft") : "") +
    btn("close", first ? "Skip" : "Cancel", "soft end") + btn("saveName", "Save", "primary") + "</div>",
    { naming: true, first })
}

export function nameSetting(s) {
  return btn("editName", icon("pencil") + 'Display name<span class="end clip">' +
    esc(s.displayName || "Set name") + "</span>", "wide preferenceAction")
}
