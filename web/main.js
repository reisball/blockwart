import { mount } from "svelte";
import App from "./App.svelte";
import Guide from "./Guide.svelte";
import "./style.css";
const guide = new URLSearchParams(location.search).get("agent") === "setup";
document.addEventListener(
  "DOMContentLoaded",
  () => mount(guide ? Guide : App, { target: document.getElementById("app") }),
  { once: true },
);
