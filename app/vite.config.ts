import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri-friendly: fixed port, no clearScreen so Tauri logs survive.
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 1420, strictPort: false },
});
