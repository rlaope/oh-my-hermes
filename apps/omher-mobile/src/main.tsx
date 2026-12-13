import { createRoot } from "react-dom/client";
import { setLang } from "../../omher/src/i18n";
import "../../omher/src/theme/tokens.css";
import { App } from "./App";
import { mobileLanguage } from "./preferences";
import "./mobile.css";

setLang(mobileLanguage());
createRoot(document.getElementById("root")!).render(<App />);
