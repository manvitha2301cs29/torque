import React, { useEffect, useState } from "react";
import { net } from "./api";

export default function OfflineBanner({ text, queuedText }) {
  const [state, setState] = useState(net.state);
  useEffect(() => { setState(net.state()); return net.watch(setState); }, []);
  if (state.online && !state.queued) return null;
  return (
    <div role="status" className="bg-hotdark text-white text-[13px] font-semibold px-4 py-2 flex flex-wrap gap-x-3 justify-center">
      {!state.online && <span className="pulse">{text}</span>}
      {state.queued > 0 && <span>{queuedText(state.queued)}</span>}
    </div>
  );
}
