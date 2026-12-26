import "@fontsource-variable/onest";
import { createRoot } from "react-dom/client";
import { applyAccent, loadSavedAccent } from "./accent";
import { App } from "./App";
import "./styles.css";

// Apply the saved accent before React's first paint so non-red presets never flash red.
applyAccent(
  loadSavedAccent(),
  document.documentElement.dataset.theme,
  null,
  null,
);

createRoot(document.getElementById("root")!).render(<App />);
