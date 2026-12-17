# Lumel Devtools

Un CLI con las herramientas de desarrollo que se repiten en todos los repos. Se corre
**desde el directorio de cualquier proyecto** y deduce del cwd lo que necesita saber:
stack, puerto, base de datos, variables de entorno.

Está pensado sobre todo para que un agente de código pueda **verificar lo que escribió**:
levantar la app, abrirla en un navegador real, hacer click, y leer los errores de consola y
los requests fallidos en vez de suponer que anda. Y para que una persona haga lo mismo sin
acordarse de ningún comando: `ldt` solo abre un menú.

No se instala en ningún proyecto ni le agrega dependencias: es Python puro contra librerías
que ya están en el sistema.

```
$ ldt browser check http://localhost:3000/panel
HTTP 200 http://localhost:3000/panel
titulo: Panel
problemas: 2
  [console]   Warning: Each child in a list should have a unique "key" prop.
  [network]   GET /api/stats -> HTTP 500
screenshot: C:\Users\vos\.ldt\shots\default-1790024289.png
```

## Requisitos

- Python 3.10+
- [Playwright](https://playwright.dev/python/) y su Chromium, para `ldt browser`
- `psycopg2`, para `ldt db`
- `markdownify`, para `ldt md`
- en Linux/macOS, `ss` (iproute2) o `lsof`, para `ldt ports` — en Windows alcanza con
  `netstat`, que ya viene

`ldt doctor` dice qué falta y `ldt doctor --install` lo instala.

## Instalación

En Windows:

```powershell
git clone https://github.com/lumel-dev/ldt.git
python .\ldt\ldt.py doctor --install                          # dependencias
powershell -ExecutionPolicy Bypass -File .\ldt\install.ps1    # PATH + regla para agentes
```

En Linux o macOS:

```sh
git clone https://github.com/lumel-dev/ldt.git
python3 ./ldt/ldt.py doctor --install    # dependencias
./ldt/install.sh                         # PATH + regla para agentes
```

Los dos instaladores son idempotentes y hacen lo mismo: dejan `ldt` invocable y escriben
`rules/ldt.md` entre marcadores en el archivo de instrucciones de tus agentes
(`~/.claude/CLAUDE.md` por defecto; `--agent-file` / `-AgentFile` apunta a otro, y
`--no-rule` / `-NoRule` saltea ese paso). `install.sh` linkea `bin/ldt` en `~/.local/bin`
y, si ese directorio no está en tu PATH, te imprime la línea para agregarlo — no edita el
rc de tu shell por su cuenta.

En Windows, `-ToolsSync` registra además una tarea semanal que corre `ldt tools sync` (ver
`ldt tools` más abajo).

Sin PATH, todo se puede invocar como `python /ruta/a/ldt/ldt.py <...>`.

## Comandos

| Comando | Para qué |
|---|---|
| `ldt` | Menú interactivo: elegir con las flechas, sin escribir comandos |
| `ldt help` | La lista completa de comandos, con ejemplos |
| `ldt scan` | Qué es este proyecto: stack, cómo se levanta, puerto, entorno, git |
| `ldt scan --all <carpeta>` | Todos los proyectos de una carpeta de trabajo, en una llamada |
| `ldt status` | Qué dejó `ldt` corriendo: dev servers, navegadores, puertos |
| `ldt browser` | Navegador real controlable, con sesión que sobrevive entre comandos |
| `ldt dev` | Server de desarrollo en background + sus logs |
| `ldt test` | Correr la suite de tests del proyecto |
| `ldt docker check` | Buildear la imagen Docker en local (el árbol actual o un PR) antes de mergear |
| `ldt tools` | Node, Python, uv, pnpm y Rust de tu máquina contra los que usan tus repos |
| `ldt agents` | Los agentes de código que corren en [Herdr](https://herdr.dev): estado por repo, abrir o enfocar uno |
| `ldt ports` | Qué escucha en cada puerto, y matar al que quedó colgado |
| `ldt db` | Consultar la base PostgreSQL del proyecto (dev y solo lectura por defecto; `--prod` para producción) |
| `ldt http` | Requests con salida legible; esperar a que un server levante |
| `ldt env` | Qué variables faltan, sin imprimir secretos |
| `ldt md` | HTML (archivo, URL o stdin) a Markdown, para leer contenido gastando menos tokens |
| `ldt cleanup` | Cerrar el dev server y el navegador que quedaron abiertos |
| `ldt doctor` | Verificar (o instalar) lo que necesita; `--fix` limpia lo colgado |

Todos aceptan `--json` para salida estructurada y `--cwd <ruta>` para trabajar sobre otro
directorio.

### El menú

`ldt` sin argumentos abre un menú navegable con las flechas: los grupos arriba, y "todos
los comandos" como una opción más en vez de un volcado apenas se ejecuta el CLI. La
cabecera dice qué proyecto es y qué hay vivo ahora mismo.

Sólo se abre en una terminal de verdad. Si la salida está capturada (un agente), si se pasó
`--json` o si está `LDT_NO_MENU=1`, `ldt` imprime un cartel corto y sale: un menú que espera
una tecla en un proceso sin `stdin` cuelga para siempre.

### `ldt browser`

Un Chromium de Playwright que queda vivo entre invocaciones: cada comando actúa sobre la
misma pestaña, con la misma sesión y las mismas cookies. Es lo que permite hacer
"abrir → loguearse → click → mirar errores" en pasos separados.

```bash
ldt browser check http://localhost:3000    # cargar, reportar errores y sacar screenshot
ldt browser snapshot                       # árbol ARIA de la página (barato en tokens)
ldt browser elements                       # elementos interactivos, numerados @1, @2, ...
ldt browser click @3
ldt browser fill @2 "test@example.com"
ldt browser press Enter
ldt browser errors                         # errores de JS, de consola y requests fallidos
ldt browser shot --full                    # devuelve el path del png
ldt browser close
```

El target de `click`/`fill`/`hover` puede ser un `@N` de `elements` o cualquier selector de
Playwright (`#id`, `.clase`, `text=Guardar`, `role=button[name="Guardar"]`).

**El navegador se abre limpio y al cerrarse se pierde todo.** Es a propósito: un navegador
de desarrollo con estado viejo miente. Lo que dura es la sesión *mientras está abierta*,
que es justamente para lo que sirve el daemon.

**Login manual.** Cuando una ruta pide login, `check` lo detecta (input de password, URL de
login, 401/403) y relanza el Chromium **visible**, frenando con exit code 2. El login lo
hace una persona, no el agente:

```bash
ldt browser login http://localhost:3000/login   # ventana visible; el usuario se loguea
ldt browser goto http://localhost:3000/panel    # mismo browser, ya autenticado
```

Ese login vale mientras el browser siga abierto. `--profile <nombre>` guarda el perfil en
disco y sobrevive al cierre, pero es la excepción, no el default.

**Una sesión por proyecto.** Cada repo tiene su propio browser (la sesión se llama como el
proyecto), así que dos agentes trabajando en repos distintos no se navegan ni se cierran la
página uno al otro. `-s <nombre>` o `LDT_BROWSER_SESSION` abren otro independiente: dos
usuarios distintos a la vez, o dos agentes sobre el mismo repo.

### `ldt dev`

```bash
ldt dev start            # detecta el stack y arranca detached
ldt dev list             # qué corre, si ya escucha (ready) y en qué URL
ldt dev logs --errors    # solo las líneas que parecen errores
ldt dev logs --follow    # seguir el log en vivo
ldt dev stop
```

Detecta Next, Vite, Astro, Nuxt, Remix, SvelteKit, Angular, CRA y servers Node (Express,
Fastify, Hono, Nest, Koa); FastAPI, Flask y Django, con el Python del `.venv` del repo si
tiene uno; Laravel, Rails, Flutter web, Go, `docker compose` y PHP estático. Si el puerto
cambia, se lo pasa al comando en el formato de cada uno (`--port`, `-p`, `runserver N`,
`--web-port`, `-S host:N`). Si no acierta, `--cmd`.

`dev start --settle 0` vuelve en el acto; después, `dev list` dice cuándo quedó escuchando
(`ready`) y la URL que anunció en su log.

**No mata lo que no es suyo.** Si el puerto está tomado por otro proceso (típicamente el
`pnpm dev` que levantaste vos a mano), arranca en el siguiente libre y lo dice; `--force`
mata al ocupante. Y al parar mata sólo el proceso que arrancó él, no a quien tenga el
puerto en ese momento.

El proceso sobrevive a la sesión que lo lanzó y la salida queda en
`~/.ldt/logs/<proyecto>.log`.

### `ldt cleanup`

Lo que hace útiles a `dev` y a `browser` —que sobrevivan al comando que los lanzó— es
también lo que deja un `pnpm dev` tomando el puerto y un Chromium comiendo RAM cuando la
tarea terminó. `cleanup` es el "cerrar todo" de un solo paso, y va **al final de la tarea,
no entre pasos**: cerrar el browser a mitad de camino borra el login y el estado de la
página, y hay que rehacer el flujo.

```bash
ldt cleanup            # dev servers y browsers de ESTE proyecto
ldt cleanup --dev      # sólo el dev server, el browser sigue vivo
ldt cleanup --browser
ldt cleanup --all      # todo lo que ldt tenga vivo, de cualquier proyecto
```

Por defecto está scopeado al proyecto (los dev servers levantados desde su directorio y las
sesiones de browser abiertas desde ahí): pueden convivir dos sesiones de agente en repos
distintos sin apagarse el server entre sí. Lo de otros proyectos se lista, no se toca.

**Nada que no haya levantado `ldt` se toca nunca**, ni con `--all`. Lo único que se cierra
siempre son los "huérfanos": Chromiums que quedaron vivos sin archivo de sesión, que nadie
puede usar. `ldt status` los muestra y `ldt doctor --fix` también los limpia.

### `ldt docker check`

Es común que la CI corra lint y tests pero no construya la imagen: eso lo hace recién la
plataforma de deploy (Coolify, Render, Railway…). Un cambio que rompe el Dockerfile, o una
dependencia que necesita algo que la imagen slim no trae, pasa la CI en verde y explota en
el deploy. `docker check` hace ese build en tu máquina, sin gastar minutos de CI.

```bash
ldt docker check                            # el árbol de trabajo actual, con lo que no commiteaste
ldt docker check --pr 65                    # la rama de un PR (ej. de Dependabot), en un worktree aparte
ldt docker check --build-env DATABASE_URL   # variable de build: sin valor va un placeholder
ldt docker check --smoke "node -v"          # además, correr un comando adentro de la imagen
```

Necesitás Docker corriendo y, para `--pr`, que el remoto sea GitHub (baja `refs/pull/N/head`).
Si la imagen trae playwright para Python, además levanta Chromium adentro, porque el build
puede pasar y el browser no arrancar. Al terminar borra la imagen (`--keep` para dejarla),
el worktree del PR y las capas de build de Docker sin uso hace 24 horas (de cualquier proyecto);
la caché de paquetes de los cache mounts queda. La salida completa va a
`~/.ldt/logs/<proyecto>-docker[-prN].log`.

**Las variables que el deploy le pasa al build no existen en local.** Un `next build` que
importa la base al recolectar las rutas falla con "Falta DATABASE_URL". Pasala con
`--build-env DATABASE_URL`: va un placeholder, porque el build no se conecta. No se leen
del archivo de entorno del proyecto: ahí suele estar producción y el valor quedaría en la
cache de build.

Para no repetirlas en cada corrida, guardalas una vez en `~/.ldt/docker-build-env.json`,
por nombre de repo (el del remoto `origin`). `null` va con un placeholder; un string es el
valor tal cual, así que **sólo valores públicos**:

```json
{
  "mi-web": { "NEXT_PUBLIC_SITE_URL": null, "CMS_API_URL": "https://cms.example.com" },
  "mi-panel": { "DATABASE_URL": null }
}
```

`docker check` las aplica solas y avisa cuáles usó. Un `--build-env` explícito pisa la
misma clave.

### `ldt tools`

Compara Node, Python, uv, pnpm y Rust de tu máquina con los que usan tus repos en su rama default
(los `FROM` de los Dockerfiles, el `setup-uv` de la CI y el `packageManager`), y para pnpm,
corepack y uv también con lo último publicado, que Dependabot y Renovate no siguen.

```bash
ldt tools check            # local / repos / última publicada, y qué repos quedaron desalineados
ldt tools sync --dry-run   # qué actualizaría
ldt tools sync             # lleva tu máquina a la versión de los repos (pnpm self-update, winget y rustup)
```

Rust cuenta si algún repo tiene `Cargo.toml` (en la raíz o en `src-tauri/`). Como ningún repo
fija una versión, la referencia es la última estable, y `sync` la instala con
`rustup update stable` si quedaste atrás. Si `cargo` o `rustc` están compilando algo, lo deja
para la próxima corrida. Tauri no entra acá: es una dependencia de cada repo, no de la máquina.

Los repos se buscan hasta tres niveles debajo de la carpeta donde clonaste `ldt`; si los tenés
en otro lado, pasala con `--root` o `LDT_REPOS`. Un repo viejo a propósito, que no querés que
cuente como desalineado, va con `--ignore <repo>` o `LDT_TOOLS_IGNORE=a,b`.

`sync` nunca te deja adelante de los repos: lo que anda en tu máquina tiene que andar en el
deploy, y si estás adelante sólo te lo avisa. En Windows, Node, Python y uv se instalan con
winget en la versión exacta (Node y Python son de toda la máquina, así que Windows pide
confirmar el UAC); en Linux y macOS se actualiza pnpm y del resto te dice qué versión
instalar. `install.ps1 -ToolsSync` lo deja corriendo los lunes a las 10 (o apenas prendés la
PC, si estaba apagada), con el resultado en `~/.ldt/logs/tools-sync.log`.

### `ldt agents`

Habla con [Herdr](https://herdr.dev), el multiplexor donde corren los agentes de código, por su
propia CLI.

```bash
ldt agents status            # servidor vivo, workspaces, y cada agente: repo, estado, desde cuándo
ldt agents open .            # enfoca el agente de este repo, o abre un workspace con Claude Code
ldt agents open ../api --agent codex
ldt agents focus w2:p1       # enfocar un agente por pane o nombre (los que da status)
ldt agents status --session prueba   # otra sesión de Herdr (default: la de siempre)
```

`open` nunca duplica: si ya hay un pane parado en el repo, lo enfoca (si hay varios agentes, el que
espera una respuesta). Ninguno arranca el servidor de Herdr ni cierra nada; sin Herdr o sin
servidor responden con un error claro (`error.code` en `--json`: `herdr_missing`,
`server_not_running`). Herdr no guarda desde cuándo un agente está en su estado: `ldt` lo anota
cuando ve el cambio, así que en un agente que recién ve es sólo una cota (sale con `+` en el texto
y `since_known: false`). Necesitás Herdr instalado o `HERDR_BIN` apuntando al binario.

#### El plugin de Herdr

`herdr-plugin/` es un plugin de Herdr con acciones sobre el repo del workspace en el que estás:
levantar y parar el dev server, abrirlo en el navegador, abrirlo en VS Code y ver los logs (un pane
abajo con `ldt dev logs -f`). Cada acción avisa en Herdr cómo salió, y lo que levanta aparece en
`ldt status` como cualquier otro `ldt dev start`. Linkealo una vez:

```bash
herdr plugin link <ruta-a-ldt>/herdr-plugin
herdr plugin action list --plugin ldt        # las acciones
```

Las acciones aparecen en el menú de Herdr del workspace. Un plugin linkeado vale para todas las
sesiones de Herdr de tu usuario; `herdr plugin unlink ldt` lo saca. Por ahora es sólo para
Windows (llama a `python`; en Linux y macOS el intérprete es `python3`).

### `ldt db`

```bash
ldt db ping
ldt db tables
ldt db schema invoices
ldt db q "select count(*) from users"
ldt db q "update users set x = 1" --write   # las escrituras necesitan --write explícito
ldt db --prod q "select count(*) from users" # la base de producción, pedida a propósito
ldt db q "select id from users" --limit 0   # sin el LIMIT 50 implícito
```

La URL sale de `DATABASE_URL` (o `POSTGRES_URL`, `DB_URL`, …) del proyecto, **salvo que exista
su variante de dev** (`DATABASE_URL_DEV`, `_DEVELOPMENT`, `_LOCAL`): ahí va a dev, y producción
se pide con `--prod` (o `--key DATABASE_URL`). Cada comando imprime por stderr a qué base fue,
con `[dev]` o `[!! PRODUCCION]`. La conexión se abre en modo read-only salvo `--write`, y escribir
en una base que no es dev pide además `--prod`. Si `q` corta en el LIMIT implícito, lo avisa.

### `ldt md`

Convierte HTML a Markdown para leer su **contenido** sin pagar el markup: en páginas reales
el resultado pesa entre el 2 % y el 30 % de los tokens del HTML.

```bash
ldt md pagina.html                     # archivo; el Markdown a stdout, el resumen a stderr
ldt md https://docs.x.com/guia -o g.md # una URL, a un archivo
curl -s <url> | ldt md - --base-url <url>
ldt md <fuente> --full                 # la página entera, no sólo el contenido principal
```

Por defecto se queda con el contenido principal: el `<main>` de la página (o el `<body>`)
sin navegación, header, footer ni banners de cookies. Si una URL ofrece su propio Markdown
(`Accept: text/markdown`), usa ese. Una página que arma JS en el cliente llega casi vacía y
lo avisa: para esas está `ldt browser`. Sirve para leer, no para depurar una UI ni escribir
selectores, que necesitan justo el markup que se tira.

## Dónde queda el estado

Todo fuera del repo en el que se trabaja, en `~/.ldt/`: `sessions/` (browsers vivos),
`daemons/` (registro por pid, para que un Chromium nunca quede invisible), `profiles/`
(perfiles con login, sólo si se usó `--profile`), `shots/` (screenshots y PDFs), `logs/`
(salida de los dev servers, de los tests, de `docker check` y de `tools sync`), `worktrees/` (los PRs que
buildea `docker check`, se borran al terminar), `procs/` (procesos levantados por `ldt dev`), `agents.json` (desde cuándo está cada agente de Herdr en su
estado).

Se puede mover con la variable de entorno `LDT_HOME`.

## Para agentes

`rules/ldt.md` es el texto a pegar en el archivo de instrucciones global del agente
(`~/.claude/CLAUDE.md`, `AGENTS.md`, lo que use) para que sepa que `ldt` existe y cuándo
usarlo. `install.ps1` lo hace solo, entre marcadores, de forma idempotente.

Lo más importante que dice esa regla: **no cerrar lo que no abrió `ldt`**, y **no cerrar el
navegador entre pasos**.

Para trabajar sobre este repo, ver `AGENTS.md`.

## Licencia

MIT.
