---
name: test_driven_dev
description: Principios de testing, pruebas unitarias y cobertura de edge cases
category: testing
---
- Escribe pruebas unitarias que cubran tanto el camino feliz (happy path) como casos extremos (edge cases: valores nulos, arrays vacíos, fallos de red).
- Aísla dependencias externas mediante mocks o stubs cuando sea necesario.
- Los tests deben ser deterministas y ejecutarse rápidamente.
- Nombres de tests expresivos: `it('should display error message when email is invalid')`.
