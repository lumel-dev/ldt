# Herramientas de desarrollo (`ldt`)

Hay un CLI, `ldt`, con herramientas para trabajar sobre **cualquier** repo: levantar la
app, verla en un navegador real, leer logs, consultar la base. Antes de escribir un script
suelto para probar algo, fijarse si `ldt` ya lo hace.

Si `ldt` no está en el PATH, invocarlo como `python <RUTA-DEL-REPO>/ldt.py <...>`.

```
ldt                                       menú interactivo (para una persona, en su terminal)
ldt help                                  la lista completa de comandos, con ejemplos
ldt scan                                  qué es este proyecto y cómo se levanta
ldt status                                qué dejó ldt corriendo: dev servers, browsers, puertos
ldt browser check <url>                   abrir la app en un Chromium real: errores + screenshot
ldt browser elements | click @N | fill    interactuar con la página (la sesión sigue viva)
ldt browser errors                        errores de JS, de consola y requests fallidos
ldt browser login <url>                   abrir el Chromium VISIBLE para que el usuario se loguee
ldt dev start | logs --errors | stop      server de desarrollo en background + sus logs
ldt test                                  correr la suite de tests del proyecto
ldt docker check [--pr N]                 buildear la imagen Docker en local (antes de mergear)
ldt ports 3000 --kill                     ver o liberar un puerto ocupado
ldt db tables | schema <t> | q "<sql>"    consultar la base PostgreSQL del proyecto
ldt http get /api/health                  requests contra el server local
ldt env check                             variables de entorno que faltan (sin mostrar valores)
ldt md <archivo|url|-> [-o x.md]          HTML a Markdown para LEER contenido con menos tokens
ldt cleanup                               cerrar lo que abrió ldt (al final, no entre pasos)
```

Reglas:

- **Un cambio de UI no está verificado hasta verlo en el browser.** Que compile y que
  pasen los tipos no dice nada del runtime: usar `ldt browser check` sobre la ruta tocada y
  mirar `ldt browser errors`.
- **No cerrar nada que no haya abierto `ldt`.** Nunca `ldt ports --kill`, `taskkill` ni
  `kill` sobre un dev server que no aparezca en `ldt dev list`: el usuario suele tener el
  suyo levantado a mano. Si el puerto está tomado por algo ajeno, `ldt dev start` ya
  arranca en el siguiente puerto libre y lo avisa; `--force` (matar al ocupante) sólo si el
  usuario lo pide. Lo mismo vale para lo que `ldt` levantó para **otro** proyecto: suele ser
  de otra sesión de agente trabajando en paralelo. `dev start`, `ports --kill`, `cleanup` y
  `browser close --all` ya lo dejan en paz; no forzarlos con `--force` / `--global`.
- **`ldt cleanup` va una sola vez, al terminar, y no si el usuario sigue trabajando.**
  Entre pasos **no se cierra nada**. El browser de desarrollo es efímero a propósito:
  cerrarlo borra las cookies, el login y el estado de la página, así que cerrarlo antes de
  terminar de probar la feature obliga a rehacer todo el flujo. Si queda abierto no pasa
  nada: se apaga solo tras 30 minutos sin uso. Para ver qué hay vivo, `ldt status`.
- **Un login lo hace siempre el usuario, a mano.** Nunca hardcodear ni tipear credenciales.
  Si una ruta pide login, `ldt browser check` lo detecta, deja el Chromium **visible** y
  frena (exit code 2); ahí hay que pedirle al usuario que se loguee en esa ventana
  (`ldt browser login <url>`). Ese login vale **sólo mientras ese browser siga abierto**:
  después de loguearse, no cerrarlo hasta terminar. Si se sabe de antemano que la ruta pide
  login, empezar directo por `ldt browser login`.
- **Si el repo tiene su propio navegador o su propio runner, usar ese.** Un proyecto con un
  entorno fijado (su `.venv`, sus versiones) no se prueba con el Chromium de `ldt`: sería
  probar algo distinto de lo que corre de verdad. `ldt browser` es para las UIs; el resto
  de `ldt` (`db`, `ports`, `dev`, `http`, `env`, `scan`) sirve igual en cualquier caso.
- **Si la CI no construye la imagen Docker, un PR en verde puede romper el deploy.** Antes
  de mergear un PR (incluidos los de Dependabot o Renovate) que toca el `Dockerfile` o las
  dependencias de un repo con Dockerfile, correr `ldt docker check --pr <N>`, y no mergear
  si falla. Si el build pide una variable que el deploy le pasa en build time (ej. "Falta
  DATABASE_URL"), repetir con `--build-env DATABASE_URL`: no es un error del PR. Y guardarla
  en `~/.ldt/docker-build-env.json` (`{"<repo>": {"DATABASE_URL": null}}`) para que la
  próxima vez vaya sola.
- `ldt db` es read-only por defecto; escribir necesita `--write` **y** que el usuario lo
  autorice, porque la URL del proyecto suele apuntar a una base real. Si el proyecto tiene
  `DATABASE_URL_DEV`, `ldt db` va a dev y producción se pide con `--prod`: **mirar la línea
  `db: … [dev]` / `[!! PRODUCCION]`** que imprime antes de sacar conclusiones, y usar
  `--limit 0` para contar o chequear "todas" las filas (si no, corta en 50 y lo avisa).
- **Para leer el contenido de un HTML, `ldt md` antes que leer el archivo crudo**: un `.html`
  en disco, una página que hace falta completa y literal (docs, changelog), o lo que devuelve un
  comando (`| ldt md -`). **No** para depurar una UI, escribir selectores o scrapers, ni editar
  el HTML: ahí hace falta justo el markup que tira. Tampoco para una pregunta puntual sobre una
  página (la herramienta de fetch del agente, si resume, es más barata), ni para SPAs o páginas
  con login (`ldt browser`). Si la línea `md:` pasa de ~6k tokens, `-o` a un archivo y leerlo
  por partes; si dice `--full` y falta algo, repetir con `--full`.
- `ldt env` nunca imprime secretos salvo `--reveal`, que no hay que usar por iniciativa
  propia.
- El detalle está en `ldt help` y `ldt <grupo> --help`.
