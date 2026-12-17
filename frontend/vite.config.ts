import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  base: './',
  plugins: [vue()],
  build: {
    outDir: fileURLToPath(new URL('../views/dashboard/', import.meta.url)),
    emptyOutDir: true,
    license: { fileName: 'licenses.md' },
    // Serve the shared UI runtime and icons in one signed asset request.
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [{ name: 'ui', test: /[\\/](@vue|@lucide|vue)[\\/]/, minShareCount: 2 }],
        },
      },
    },
    sourcemap: false,
  },
})
