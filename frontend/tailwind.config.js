/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        pearl: "#F5F6F8",
        ink: "#1D2129",
        slateMuted: "#6B7280",
        amberGold: "#D9A44E",
        matteCrimson: "#C83A32",
      },
      fontFamily: {
        sans: [
          "SF Pro Display",
          "-apple-system",
          "BlinkMacSystemFont",
          "Inter",
          "sans-serif",
        ],
        mono: [
          "SF Mono",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
      },
      borderRadius: {
        glass: "20px",
      },
    },
  },
  plugins: [],
};
