---
name: empaquetar
description: Cómo mantener la app empaquetable como ejecutable de escritorio y cómo generarlo (PyInstaller). Usar al elegir el framework de UI, al añadir dependencias pesadas, o cuando el usuario pida crear el ejecutable.
---

# Empaquetado como ejecutable

## Mientras se desarrolla (para no romperlo después)
- Rutas de recursos con una sola función `resource_path()` que funcione en desarrollo y en el bundle
  (`sys._MEIPASS`). Nunca rutas relativas al directorio de trabajo.
- `config.yaml` del usuario y los logs fuera del bundle: carpeta de usuario
  (`platformdirs.user_config_dir("Analizador")`); en el primer arranque copiar un `config.yaml` por defecto.
- Claves por entorno o por un `.env` en la carpeta de usuario; nunca dentro del ejecutable.
- Punto de entrada único: `python -m analizador` -> `main()`.
- Evita dependencias que pesan cientos de MB solo para la UI. Opciones que empaquetan bien:
  **PySide6** (nativa, la más robusta), **NiceGUI** en modo nativo (rápida de escribir),
  **Tkinter** (sin dependencias, más básica). Recomendar según lo que prefiera el usuario.

## Generar el ejecutable (cuando el usuario lo pida)
1. Entorno limpio: `python -m venv .venv-build && pip install . pyinstaller`.
2. `pyinstaller --name Analizador --windowed --onedir src/analizador/__main__.py`
   (añade `--add-data` para el config por defecto; empieza con `--onedir`, es más fácil de depurar que `--onefile`).
3. Guarda el resultado como `Analizador.spec` en el repo para que sea reproducible.
4. Prueba: abrir el ejecutable en una máquina/usuario sin Python, pulsar Analizar con el stub.
5. En macOS, firmar/notarizar requiere una cuenta de Apple Developer (de pago): **pregunta antes**.
