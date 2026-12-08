import { t } from "./i18n/index.js";

// What this server is set up for (GET /api/workspace/readiness, readiness.py), as plain functions so the page's choices can be tested without a browser.
// The service answers from the same checks its routes refuse with: a capability it says is not set up is shown as a line in place of its button or option,
// so nobody fills in a form the service would refuse on save. Not known yet (null, or a capability the answer does not name): offered as before.

/** {available, reason, action, setting?} of one capability, or null while not known. */
export const capabilityOf = (readiness, key) => readiness?.capabilities?.[key] ?? null;

/** Whether to offer it: false only when the service said it is not set up. */
export const ready = (readiness, key) => capabilityOf(readiness, key)?.available !== false;

const ADMIN_STEPS = ["set_env", "install", "install_runtime", "check_sandbox", "switch_on", "set_up_email"];

/** Every reason code the service can answer with (readiness.REASONS; tests/test_readiness.py checks the two lists match). Each has words in both languages. */
export const READINESS_REASONS = ["no_model_key", "no_hosts", "no_driver", "nobody", "token", "demo", "no_wasmtime", "no_runtime", "self_test", "switched_off", "unavailable", "no_mail_server"];

/** A reason code in words; the code itself when the page has no words for it yet. */
export function reasonText(code) {
  const words = t(`settings.setup.reason.${code}`);
  return words === `settings.setup.reason.${code}` ? code : words;
}

/** The line in place of a button or option the server is not set up for: the reason code for everyone, and for an admin (who reads the setting) what to change. */
export function notSetUpText(state, admin) {
  if (!state || state.available) return "";
  if (!admin) return t("settings.setup.ask", { reason: reasonText(state.reason) });
  if (ADMIN_STEPS.includes(state.action) && state.setting) return t(`settings.setup.admin.${state.action}`, { setting: state.setting });
  return t("settings.setup.admin.none", { reason: reasonText(state.reason) });
}

/** The Add-step menu: [[group, [{kind, off}]]]. Python is left out where it cannot run; an admin still sees it, `off` saying what to do. A group left empty goes. */
export function addStepGroups(groups, readiness, admin) {
  const python = capabilityOf(readiness, "python_step");
  return groups
    .map(([group, kinds]) => [group, kinds.flatMap((kind) => {
      if (kind !== "python" || ready(readiness, "python_step")) return [{ kind, off: null }];
      return admin ? [{ kind, off: notSetUpText(python, true) }] : [];
    })])
    .filter(([, kinds]) => kinds.length);
}

/** The Server setup panel (admin): one row per capability, in the service's order. */
export const setupRows = (readiness) => Object.entries(readiness?.capabilities ?? {}).map(([key, state]) => ({
  key, label: t(`settings.setup.cap.${key}`), available: state.available, text: state.available ? t("settings.setup.ready") : notSetUpText(state, true),
}));

/** The notice channels offered: e-mail ones only once e-mail is set up, or when the saved choice already uses e-mail (so it can still be read and changed). */
export const channelChoices = (channels, readiness, current) => (ready(readiness, "email") || (current && current !== "in_app") ? channels : channels.filter((c) => c === "in_app"));
