import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, Navigate, RouterProvider } from "react-router-dom";
import "./styles.css";
import Layout from "./Layout";
import Dashboard from "./pages/Dashboard";
import Companies from "./pages/Companies";
import CompanyPage from "./pages/Company";
import Screener from "./pages/Screener";
import Compare from "./pages/Compare";
import MapPage from "./pages/MapPage";
import { Settings, Help, Account, NotFound } from "./pages/Misc";

const router = createBrowserRouter([
  {
    element: <Layout />,
    children: [
      { path: "/", element: <Dashboard /> },
      { path: "/companies", element: <Companies /> },
      { path: "/company/:ticker", element: <CompanyPage /> },
      { path: "/screener", element: <Screener /> },
      { path: "/compare", element: <Compare /> },
      { path: "/news", element: <Navigate to="/" replace /> },
      { path: "/map", element: <MapPage /> },
      { path: "/settings", element: <Settings /> },
      { path: "/help", element: <Help /> },
      { path: "/account", element: <Account /> },
      { path: "*", element: <NotFound /> },
    ],
  },
]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
