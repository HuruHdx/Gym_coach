import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { FeedbackHost } from "./feedback";
import { queryClient } from "./lib/queryClient";
import "../../gym-ui/tokens.css";
import "../../gym-ui/base.css";
import "../../gym-ui/components.css";
import "./index.css";
import { syncNativeStatusBar } from "./lib/native";
import { preloadSkinImages, useSkinStore } from "./store/skin";

function Root() {
  const skin = useSkinStore((s) => s.skin);
  React.useEffect(() => {
    document.documentElement.setAttribute("data-theme", skin);
    document.documentElement.setAttribute("data-skin", skin);
    document.body.style.background = "";
    preloadSkinImages(skin);
    void syncNativeStatusBar(skin);
  }, [skin]);
  return (
    <>
      <App />
      <FeedbackHost />
    </>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Root />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
