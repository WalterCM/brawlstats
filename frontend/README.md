# Brawl Stats — Frontend (React + Vite)

Interfaz web SPA para el asistente de draft, historial de batallas, perfiles de brawlers/mapas/modos y dashboard de clubes.

---

## Stack

- **React 19** + **React Router 7**
- **Vite 8**
- **Vitest** + **Testing Library** + **jsdom**
- **ESLint 10**

---

## Scripts

```bash
npm install
npm run dev       # Servidor de desarrollo (proxy /api -> http://127.0.0.1:8000)
npm run build     # Compila a dist/
npm run lint      # Ejecuta ESLint
npm test          # Ejecuta Vitest
```

---

## Conexión con el Backend

- El cliente REST en [`src/services/api.js`](./src/services/api.js) realiza peticiones relativas a `/api` usando `Authorization: Token <token>`.
- **En local:** [`vite.config.js`](./vite.config.js) redirige `/api` hacia `http://127.0.0.1:8000`.
- **En producción (Vercel):** [`../vercel.json`](../vercel.json) sirve el build de `frontend/dist` y enruta `/api/(.*)` hacia el backend WSGI en [`../api/index.py`](../api/index.py).
