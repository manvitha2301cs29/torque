import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "vis-timeline/styles/vis-timeline-graph2d.css";
import "./index.css";
import App from "./App.jsx";
import Login from "./Login.jsx";
import MechanicApp from "./MechanicApp.jsx";
import CustomerApp from "./CustomerApp.jsx";
import Presenter from "./Presenter.jsx";
import Join from "./Join.jsx";
import { setToken, store } from "./api";

function Root() {
  const [session, setSession] = useState(() => store.get("torque_session"));
  const [hash, setHash] = useState(location.hash);

  useEffect(() => {
    const f = () => setHash(location.hash);
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);

  if (session) setToken(session.token);

  const signIn = (s) => { store.set("torque_session", s); setToken(s.token); setSession(s); };
  const signOut = () => { store.del("torque_session"); setToken(null); setSession(null); location.hash = ""; };

  if (location.pathname.startsWith("/join")) return <Join onJoined={signIn} />;
  if (!session) return <Login onSignIn={signIn} />;
  const { user, token } = session;
  if (user.role === "manager" && hash === "#presenter") return <Presenter managerSession={session} onExit={() => { location.hash = ""; }} />;
  if (user.role === "manager") return <App user={user} token={token} onLogout={signOut} />;
  if (user.role === "mechanic") return <MechanicApp user={user} token={token} onLogout={signOut} />;
  return <CustomerApp user={user} token={token} onLogout={signOut} />;
}

createRoot(document.getElementById("root")).render(<Root />);
