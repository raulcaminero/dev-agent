---
name: portfolio_architecture
description: Reglas y arquitectura específicas de proyectos de portfolio personal
category: architecture
---
### 1. Separación de Datos y Componentes
- Todo el contenido editable (proyectos, experiencia laboral, enlaces sociales, biografía, habilidades) está centralizado en `data/content.ts`.
- Evita quemar información personal o textos estáticos directamente en los componentes si corresponden al modelo de datos. Modifica o extiende las interfaces y constantes en `data/content.ts`.

### 2. Estructura de Componentes (`components/`)
- `components/Section.tsx`: Envoltorio estándar para cada sección de la página. Usa `components/Reveal.tsx` para animaciones de entrada suave al hacer scroll.
- `components/ProjectCard.tsx`: Renderiza cada tarjeta de proyecto con soporte para enlaces a demo/código y badges de tecnologías.
- `components/Badge.tsx`: Usa la paleta de variantes definidas en `variantStyles` (e.g. `primary`, `secondary`, `outline`).
- `components/ThemeToggle.tsx`: Manejo de tema claro/oscuro compatible con la clase `dark` de Tailwind.

### 3. Rutas y Metadata (`app/`)
- `app/layout.tsx`: Configuración global de fuentes (`Inter`), `viewport`, SEO `metadata` y Schema.org JSON-LD (`personJsonLd`).
- `app/page.tsx`: Punto de entrada único (Single Page Portfolio) que orquesta las secciones en orden: Hero -> About -> Experience -> Projects -> Skills -> Contact -> Footer.

### 4. Estilos y Accesibilidad
- Diseño Mobile-First con Tailwind CSS.
- Todo enlace externo debe incluir `target="_blank" rel="noopener noreferrer"`.
- Los botones de solo icono deben tener `aria-label` descriptivo.
