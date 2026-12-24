// The editor (part C): stub. It only shows that the page, its files and the API are connected.
import { read } from "./api.js";

const hint = document.getElementById("hint");
read("api/state").then(({ status, body }) => {
  hint.textContent = status === 200 ? "The map editor is not built yet (app " + body.version + ")." : body.text;
}).catch(() => { hint.textContent = "Connection to the app lost."; });
