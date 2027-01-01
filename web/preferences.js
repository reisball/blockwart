import { derived, writable } from "svelte/store";
import { de } from "./de.js";

export const languages = { en: "English", de: "Deutsch" };
const translations = { de };
const root = document.documentElement;
const media = window.matchMedia("(prefers-color-scheme: dark)");
const system = writable(media.matches);
media.addEventListener("change", (event) => system.set(event.matches));

function preference(key, choices, fallback) {
  const valid = (value) => (choices.includes(value) ? value : fallback);
  let initial = fallback;
  try {
    initial = valid(localStorage.getItem(key));
  } catch {}
  const store = writable(initial);
  store.subscribe((value) => {
    try {
      if (localStorage.getItem(key) !== value) localStorage.setItem(key, value);
    } catch {
      /* Private browsing can disable persistent storage. */
    }
  });
  window.addEventListener("storage", (event) => {
    if (event.key === key || event.key === null) store.set(valid(event.newValue));
  });
  return store;
}

export const lang = preference("bwLang", Object.keys(languages), "en");
export const appearance = preference("bwTheme", ["light", "dark", "system"], "system");
export const theme = derived([appearance, system], ([selected, dark]) =>
  selected === "system" ? (dark ? "dark" : "light") : selected,
);
export const translator = derived(lang, (locale) => {
  const dictionary = translations[locale];
  return (english, context) => {
    const key = context ? context + "|" + english : english;
    return dictionary && Object.hasOwn(dictionary, key) ? dictionary[key] : english;
  };
});
lang.subscribe((value) => {
  root.lang = value;
  document.title = value === "de" ? "Blockwart · Lokal" : "Blockwart · Local";
});
theme.subscribe((value) => {
  root.dataset.theme = value;
});
export const formatTime = derived(lang, (locale) => {
  const dates = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" });
  return (value) => (value ? dates.format(new Date(value)) : "—");
});
