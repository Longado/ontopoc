import { useEffect, useState } from "react";
import { getReadiness } from "./api.js";
import { useAuth } from "./Auth.jsx";

// What this server is set up for, read once and shared by every part of the page that asks (readinessModel.js says what each answer means). Read again after
// a change in Settings (forgetReadiness), since the Python switch and the mail server live there, and for another person signed in (an admin reads more); a
// failed read is the same as not known (null): the page then offers everything as before and the service decides.
let asked = null;
let askedFor;
const listeners = new Set();

export function forgetReadiness() {
  asked = null;
  for (const again of listeners) again();
}

const read = (who) => {
  if (askedFor !== who) asked = null;
  askedFor = who;
  asked ??= getReadiness().catch(() => null);
  return asked;
};

/** The readiness answer, or null while it is read or when it could not be. */
export function useReadiness() {
  const who = useAuth().user?.id ?? null;
  const [found, setFound] = useState(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    const again = () => setRound((n) => n + 1);
    listeners.add(again);
    return () => listeners.delete(again);
  }, []);
  useEffect(() => {
    let live = true;
    read(who).then((r) => live && setFound(r));
    return () => {
      live = false;
    };
  }, [round, who]);
  return found;
}
