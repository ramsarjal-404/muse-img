import "@fontsource-variable/martian-mono";
import "@fontsource-variable/schibsted-grotesk";
import "@fontsource/young-serif";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App, Overlay } from "./App";
import { DeskProvider } from "./desk";
import { LiveProvider } from "./live";
import "./styles.css";
import { ShellProvider } from "./ui";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ShellProvider>
      <LiveProvider>
        <DeskProvider>
          <App />
          <Overlay />
        </DeskProvider>
      </LiveProvider>
    </ShellProvider>
  </StrictMode>,
);
