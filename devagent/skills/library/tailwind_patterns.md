---
name: tailwind_patterns
description: Guía de UI/UX, diseño responsive y accesibilidad con Tailwind CSS
category: ui
---
- Diseño Mobile-First: diseña primero para móviles y añade breakpoints progresivos (`sm:`, `md:`, `lg:`, `xl:`).
- Accesibilidad (a11y):
  - Todo botón o enlace interactivo debe tener `aria-label` o texto visible.
  - Asegura contraste suficiente entre texto y fondo.
  - Indicadores de foco visibles (`focus:ring-2 focus:ring-offset-2`).
- Interactividad fluida: utiliza transiciones suaves (`transition-all duration-200 ease-in-out`) y estados `hover:`, `active:`.
- Coherencia de espaciado: respeta la escala de Tailwind (`p-4`, `m-6`, `gap-4`).
