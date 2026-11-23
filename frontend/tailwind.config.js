/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        hpc: {
          dark: "#0a0f1d",
          card: "#111827",
          panel: "#1f2937",
          border: "#374151",
          borderLight: "#4b5563",
          accent: "#3b82f6",
          accentHover: "#2563eb",
          success: "#10b981",
          warning: "#f59e0b",
          danger: "#ef4444",
          text: "#f9fafb",
          textMuted: "#9ca3af",
        }
      }
    },
  },
  plugins: [],
}
