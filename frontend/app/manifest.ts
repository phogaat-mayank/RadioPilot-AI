import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "RadioPilot AI",
    short_name: "RadioPilot",
    description: "Hybrid AI FM & web radio automation studio with live streaming and NOVA co-pilot.",
    start_url: "/",
    scope: "/",
    display: "standalone",
    background_color: "#06080d",
    theme_color: "#06080d",
    categories: ["music", "entertainment", "news"],
    icons: [
      {
        src: "/icons/icon-192.png",
        sizes: "192x192",
        type: "image/png",
        purpose: "any",
      },
      {
        src: "/icons/icon-512.png",
        sizes: "512x512",
        type: "image/png",
        purpose: "any",
      },
      {
        src: "/icons/icon-maskable-512.png",
        sizes: "512x512",
        type: "image/png",
        purpose: "maskable",
      },
    ],
    shortcuts: [
      {
        name: "Live Studio",
        short_name: "Live",
        description: "Open the live broadcast player and studio dashboard",
        url: "/",
        icons: [{ src: "/icons/icon-192.png", sizes: "192x192" }],
      },
      {
        name: "Music Library",
        short_name: "Library",
        description: "Browse songs in the station library",
        url: "/library",
        icons: [{ src: "/icons/icon-192.png", sizes: "192x192" }],
      },
    ],
  };
}
