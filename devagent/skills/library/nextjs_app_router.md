---
name: nextjs_app_router
description: Convenciones para Next.js 14+ con App Router y TypeScript
category: frontend
---
- Usa Server Components por defecto en `app/`. Añade `'use client'` únicamente cuando uses hooks interactivos (`useState`, `useEffect`) o eventos de usuario (`onClick`, `onChange`).
- Coloca componentes reutilizables en `components/` y datos/constantes en `data/`.
- Mantén la estructura de rutas limpia en `app/`.
- Para estilos, usa Tailwind CSS de manera idiomática, asegurando diseño responsive (`sm:`, `md:`, `lg:`) y soporte modo oscuro (`dark:`).
- Usa Next.js `Image` y `Link` optimizados en lugar de `<img>` y `<a>`.
