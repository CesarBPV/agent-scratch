// Íconos de trazo propios (24x24). Ninguno es un logo de un banco real.
import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement> & { size?: number };

function make(paths: string[]) {
  return function Icon({ size = 22, ...props }: IconProps) {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9} strokeLinecap="round" strokeLinejoin="round" aria-hidden {...props}>
        {paths.map((d) => (
          <path key={d} d={d} />
        ))}
      </svg>
    );
  };
}

export const IconHome = make(["M3 11.5 12 4l9 7.5", "M5.5 10v9.5h13V10", "M10 19.5v-5h4v5"]);
export const IconCard = make(["M3 6.5h18v11H3z", "M3 10h18", "M7 14.5h3"]);
export const IconTransfer = make(["M4 8h14l-3.5-3.5", "M20 16H6l3.5 3.5"]);
export const IconClaim = make(["M6 3.5h9l3.5 3.5v13.5H6z", "M14.5 3.5V7h4", "M9 11.5h6", "M9 15h4"]);
export const IconReceipt = make(["M6 3.5h12v17l-2-1.3-2 1.3-2-1.3-2 1.3-2-1.3-2 1.3z", "M9 8.5h6", "M9 12h6", "M9 15.5h3"]);
export const IconUser = make(["M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M4.5 20.5c1.2-3.6 4-5.5 7.5-5.5s6.3 1.9 7.5 5.5"]);
export const IconBell = make(["M6 16.5V11a6 6 0 1 1 12 0v5.5l1.5 2h-15z", "M10 20.5a2 2 0 0 0 4 0"]);
export const IconChevron = make(["M9 5.5 15.5 12 9 18.5"]);
export const IconBack = make(["M15 5.5 8.5 12l6.5 6.5"]);
export const IconCheck = make(["M5 12.5l4.5 4.5L19 7.5"]);
export const IconPercent = make(["M6 18 18 6", "M7.5 9.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4z", "M16.5 18.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"]);
export const IconPhone = make(["M7.5 3h9v18h-9z", "M11 18h2"]);
export const IconQr = make(["M4 4h6v6H4z", "M14 4h6v6h-6z", "M4 14h6v6H4z", "M14 14h2v2h-2z", "M18 18h2v2h-2z", "M18 14h2", "M14 18v2"]);
export const IconLogout = make(["M14 4.5h5v15h-5", "M10 16.5 14.5 12 10 7.5", "M14.5 12H4"]);
export const IconInbox = make(["M3.5 13.5 6 5h12l2.5 8.5V19h-17z", "M3.5 13.5h5l1.5 2.5h4l1.5-2.5h5"]);
export const IconPulse = make(["M3 12h4l2.5-6 5 12L17 12h4"]);
export const IconChat = make(["M4 5h16v11H9l-5 4z", "M8 9.5h8", "M8 12.5h5"]);
export const IconFlask = make(["M9.5 3.5h5", "M10.5 3.5V9L5 19.5h14L13.5 9V3.5", "M7.5 15h9"]);
export const IconChart = make(["M4 20V4", "M4 20h16", "M8.5 16v-5", "M13 16V8", "M17.5 16v-3"]);
export const IconRefresh = make(["M19.5 12a7.5 7.5 0 1 1-2.2-5.3", "M19.5 4.5v4h-4"]);
export const IconPlay = make(["M7.5 5v14l11-7z"]);
export const IconSpark = make(["M12 3.5v4", "M12 16.5v4", "M3.5 12h4", "M16.5 12h4", "M6 6l2.5 2.5", "M15.5 15.5 18 18", "M6 18l2.5-2.5", "M15.5 8.5 18 6"]);
export const IconExternal = make(["M14 4.5h5.5V10", "M19.5 4.5 11 13", "M18 14v5.5H4.5V6H10"]);
export const IconBook = make(["M4.5 5.5A2 2 0 0 1 6.5 3.5H19v14H6.5a2 2 0 0 0-2 2z", "M4.5 19.5a2 2 0 0 0 2 2H19v-4", "M8.5 7.5h6"]);
export const IconShield = make(["M12 3.5 19 6v5.5c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6z", "M9 12l2 2 4-4"]);

/** La marca ficticia: una "D" naranja en un cuadro blanco. */
export function BrandMark({ size = 34 }: { size?: number }) {
  return (
    <span className="brand-mark" style={{ width: size, height: size }}>
      <svg width={size * 0.62} height={size * 0.62} viewBox="0 0 24 24" aria-hidden>
        <path d="M6 4.5h6.5a7.5 7.5 0 0 1 0 15H6z" fill="none" stroke="#ff7800" strokeWidth={3.2} strokeLinejoin="round" />
        <path d="M6 12h5" stroke="#002a8d" strokeWidth={3.2} strokeLinecap="round" />
      </svg>
    </span>
  );
}

export function Brand({ subtitle }: { subtitle?: string }) {
  return (
    <span className="brand">
      <BrandMark />
      <span className="brand-name">
        Banco Demo
        {subtitle && <small>{subtitle}</small>}
      </span>
    </span>
  );
}
