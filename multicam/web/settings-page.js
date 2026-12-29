// Multicam's own settings as a part of GORILLAGEAR Studio's Settings: the cameras, the lights and, under Wi-Fi and devices, the
// phones that may come in. It is the same page in a second frame (in-studio.js), with only these shown, each in a card.
"use strict";

function initSettingsPage() {
  const page = el("div", { id: "settingsPage" });
  const card = (entry, title, ...inside) => el("section", { class: "sp-card", "data-entry": entry, "data-name": title }, ...inside);
  const lights = card("cameras", "Lights", el("h2", {}, "Lights"), $("#lightCards"), $("#lightAdd"));
  page.append(
    card("cameras", "Your cameras", el("h2", {}, "Your cameras"), $("#camList")),
    card("cameras", "Add a camera", $("#camSide")),
    card("cameras", "Who may use the cameras here", $("#lendAllowed")),
    lights,
    card("devices", "Phones and tablets on this Wi-Fi", $("#lanBox")));
  document.body.append(page);

  // Both count as open, for good: they are then drawn again at every change
  $("#manager").classList.remove("hidden");
  $("#lightSheet").classList.remove("hidden");
  resetForm();
  loadDrivers();
  renderCamList();
  // Set up, for good: rename, remove and add. How bright they are is changed under Lights
  studio.setup = true;
  renderLights();
  // The name offered for the next camera counts those there are, which are heard of a moment after the page opens
  new MutationObserver(() => {
    const name = $("#camForm").elements.name;
    if (!state.editingId && /^Camera \d+$/.test(name.value)) name.value = `Camera ${state.cameras.length + 1}`;
  }).observe($("#camList"), { childList: true });
  const edit = editCamera;
  window.editCamera = (cam) => { edit(cam); window.studioAt($("#camForm")); };

  window.giveStudioSettings({
    root: page,
    has: [
      { entry: "cameras", name: "Your cameras", words: "camera order edit remove turn off" },
      { entry: "cameras", name: "Add a camera", words: "ipad laptop pi on another device find sony dji osmo relay usb wifi plug-in" },
      { entry: "cameras", name: "Lights", words: "add a light smallrig aputure amaran bluetooth rename remove home assistant smart plug led strip wled effect" },
      { entry: "devices", name: "Phones and tablets on this Wi-Fi", words: "pin qr code phone ipad cameras" },
    ],
    show: (entry) => {
      for (const c of page.children) c.hidden = c.dataset.entry !== entry;
      if (entry === "devices") loadLan(); else if (entry === "cameras") loadDrivers();
    },
    find: (name) => [...page.children].find((c) => c.dataset.name === name),
    over: () => !$("#ask").classList.contains("hidden") || !$("#camSheet").classList.contains("hidden"),
  });
}
