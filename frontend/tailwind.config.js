export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        ink: { 900:'#0b1220', 800:'#111a2b', 700:'#1a2537', 600:'#243247' },
        slate2: { 400:'#8a97ab', 300:'#aab6c8', 200:'#cbd5e1' },
        accent: { DEFAULT:'#e05514', 600:'#c9490f', 300:'#f59e6b' },
        teal: { DEFAULT:'#0e8f8f' }
      },
      fontFamily: { sans: ['Inter','system-ui','-apple-system','Segoe UI','Roboto','sans-serif'], mono:['ui-monospace','SFMono-Regular','Menlo','monospace'] }
    }
  },
  plugins: []
}
