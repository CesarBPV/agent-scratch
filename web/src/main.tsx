import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import BackOffice from "./backoffice/BackOffice";
import MobileApp from "./mobile/MobileApp";
import { BrandMark, IconInbox, IconPhone } from "./shared/icons";
import "./styles.css";

function Landing() {
  return (
    <div className="landing">
      <div className="landing-card">
        <span className="brand">
          <BrandMark />
          <span className="brand-name">Banco Demo</span>
        </span>
        <h1>Reclamos por comisiones</h1>
        <p>
          El cliente reclama un cobro desde su app. El reclamo llega revisado contra el tarifario, sus movimientos y las
          políticas del banco, con una recomendación y una carta en borrador; un analista decide. Proyecto de curso: marca y
          datos ficticios.
        </p>
        <div className="landing-grid">
          <Link to="/app" className="landing-tile">
            <span className="tile-icon"><IconPhone /></span>
            <h2>App del cliente</h2>
            <span>Banca móvil: revisa tus comisiones, reclama un cobro y sigue la respuesta.</span>
          </Link>
          <Link to="/backoffice" className="landing-tile">
            <span className="tile-icon"><IconInbox /></span>
            <h2>Backoffice</h2>
            <span>Bandeja de reclamos con su recomendación, documentos, métricas y un asistente de consulta.</span>
          </Link>
        </div>
        <p style={{ marginTop: 28 }}><span className="demo-ribbon">Demo · datos ficticios</span></p>
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/app/*" element={<MobileApp />} />
        <Route path="/backoffice/*" element={<BackOffice />} />
        <Route path="*" element={<Landing />} />
      </Routes>
    </BrowserRouter>
  </StrictMode>,
);
