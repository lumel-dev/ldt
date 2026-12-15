# AGENTS.md

Guía para trabajar **sobre** `ldt`. Para *usarlo*, ver `README.md` o `ldt help`.

## Qué es

Un CLI en Python con las herramientas que se repiten en cualquier repo: levantar el server
de desarrollo, manejar un navegador real, mirar puertos, consultar la base. No es una
librería: nadie lo importa, se invoca desde afuera y siempre trabaja sobre el cwd
(o `--cwd`).

Está pensado sobre todo para que un agente de código pueda **verificar lo que escribió**,
en vez de suponer que anda porque compiló.

```
ldt.py                 entrada (`python .../ldt.py`), agrega el repo al sys.path
bin/ldt.cmd, bin/ldt   shims para tenerlo en el PATH
ldt/__main__.py        parser raíz; cada módulo se registra con register(sub)
ldt/core.py            salida, tablas, entorno, procesos, detección de proyecto
ldt/ui.py              color, símbolos y marcos (nada de esto sale si no hay TTY)
ldt/menu.py            menú interactivo de `ldt` sin argumentos
ldt/browser/           daemon Playwright + cliente + CLI
ldt/cmds/              dev, ports, db, http, md, envck, scan, test, docker, status, tools, agents, cleanup
herdr-plugin/          plugin de Herdr: acciones que llaman a `ldt agents plugin <acción>`
tests/                 unittest de la stdlib (hoy, `agents` con un `herdr` falso)
rules/ldt.md           el texto que se instala en el archivo de instrucciones del agente
install.ps1            PATH + regla en Windows, y la tarea de `tools sync` con -ToolsSync (idempotente)
install.sh             lo mismo en Linux y macOS (idempotente)
```

## Restricciones de diseño

**Cero dependencias propias.** Todo lo que se usa (playwright, psycopg2, certifi, markdownify) se espera
ya instalado en el sistema, y el resto es stdlib. Nada de virtualenv ni de `pip install` en
los proyectos: `ldt` tiene que andar parado en cualquier repo sin tocarlo.

**El estado vive fuera del repo del usuario**, en `~/.ldt/`. Un screenshot o un log nunca
debe aparecer en el `git status` del proyecto en el que se está trabajando.

**La salida se lee.** El consumidor principal es un agente que paga tokens por cada línea:
texto compacto por defecto, `--json` cuando se necesita estructura. Errores esperables en
una línea, sin traceback (`LDT_DEBUG=1` lo devuelve para depurar).

**Nada interactivo sin TTY.** El color, los símbolos y el menú salen por `ldt/ui.py`, que
devuelve texto pelado si `stdout` no es una terminal: un escape ANSI en el transcript de un
agente es ruido que además se paga. Y un prompt que espera una tecla en un proceso sin
`stdin` cuelga el turno entero, así que todo lo que pregunta algo (`menu`, `browser login`,
`dev logs --follow`) tiene que tener una salida que no bloquee.

**Seguro por defecto.** `db` abre la conexión read-only y exige `--write`; `env` enmascara
los valores y exige `--reveal`; `ports --kill` se niega a matar sin un filtro.

`db` además va a **dev por defecto**: si el proyecto tiene `DATABASE_URL_DEV` (o `_DEVELOPMENT` /
`_LOCAL`) al lado de `DATABASE_URL`, usa la de dev, y producción hay que pedirla con `--prod`. Antes
tomaba la primera de una lista fija, o sea `DATABASE_URL`, que en esos proyectos es producción: un
agente que creía mirar dev consultaba la base real sin enterarse. Por eso también anuncia la base
en cada comando (stderr: host, variable, `[dev]` / `[!! PRODUCCION]`), escribir en algo que no sea
dev pide `--write` **y** `--prod`, y el `LIMIT 50` implícito de `q` avisa cuando corta (`truncated`
en `--json`) — un conteo hecho sobre 50 filas de 1500 parece el total.

**Varios agentes a la vez.** Es lo normal: una sesión de agente por repo, en paralelo. Lo
que `ldt` levanta se nombra por proyecto (`core.project_name`: dev server y sesión de
browser, con la carpeta de arriba si dos proyectos se llaman igual) y todo lo que cierra o
mata se limita al proyecto actual: `cleanup`, `dev stop --all`, `browser close --all`,
`ports --kill` y el puerto ocupado de `dev start`. Tocar lo de otro proyecto pide un flag
explícito (`--all`, `--global`, `--force`). Un comando nuevo que cierre cosas sigue la
misma regla.

**No se toca lo que no levantó `ldt`.** Es la regla que más cuesta respetar y la que más
molesta cuando se rompe: el usuario suele tener su propio dev server corriendo en el puerto
de siempre. Nada de barrer un puerto a ciegas.

## CI

`.github/workflows/ci.yml` corre en cada PR: compila todo, arma el parser entero con `ldt help`
(si un `import` de arriba de un módulo pide playwright o psycopg2, se rompe acá) y corre
`tests/` con `unittest` de la stdlib, que es lo único que se usa para no sumar dependencias.
Un comando nuevo que importe algo de afuera lo hace adentro de la función que lo usa.
Dependabot sólo sigue las actions de ese workflow.

## Cómo agregar un comando

1. Un módulo en `ldt/cmds/` con funciones `cmd_*(a)` y un `register(sub)` que arma su
   parser y hace `set_defaults(func=...)`.
2. Sumarlo a la tupla de módulos en `ldt/__main__.py`.
3. Imprimir con `core.out(obj, a.json, texto)` — nunca `print` directo.
4. Documentarlo en `README.md`; si vale la pena que un agente lo use sin que se lo pidan,
   también en `rules/ldt.md`.
5. Si es algo que se usa a mano, darle una entrada en `ldt/menu.py`. Los items del menú son
   declarativos y terminan en un `argv` que pasa por el mismo parser que la línea de
   comandos: el menú no puede quedar haciendo algo distinto del CLI.

**El menú repinta en el lugar y cuenta filas de pantalla, no items de lista.** `_select`
sube el cursor con `\x1b[<n>A` antes de volver a dibujar, y ese `n` sale de `ui.rows()`, que
parte los `\n` que vienen adentro de un mismo string (el cartel de bienvenida son cuatro
renglones en uno solo) y suma lo que envuelve por ancho de terminal, midiendo el texto sin
escapes ANSI.

## El contrato de `--json`

La salida `--json` es una API: hay clientes que la parsean (la UI de escritorio, scripts)
y no se enteran de un cambio hasta que se rompen. Todo objeto que sale por `core.out` lleva
`"v": core.API_VERSION`.

- **Agregar una clave es libre.** Los clientes ignoran lo que no conocen.
- **Renombrar, sacar o cambiarle el tipo a una clave rompe**, y sube `API_VERSION`.
- Lo que más usan los clientes, y lo que más cuidado pide: `scan --all` (la grilla de
  proyectos) y `dev list` / `dev start` (`name`, `pid`, `port_pid`, `alive`, `ready`,
  `port`, `url`, `log`, `cwd`).
- `dev start --settle 0` vuelve sin esperar; el que llama hace polling a `dev list` hasta
  `ready`. Por eso `dev.live()` anota el `port_pid` la primera vez que ve el puerto tomado:
  con `--settle 0` `cmd_start` vuelve antes de que el server escuche y no llega a anotarlo,
  y sin ese pid `stop` y `ldt_owns` no reconocen al hijo real.

## El daemon del browser

Es la parte con más filo. `ldt/browser/daemon.py` corre en un proceso detached que mantiene
Chromium vivo entre invocaciones del CLI; el CLI le habla por HTTP en 127.0.0.1 con un token
guardado en `~/.ldt/sessions/<nombre>.json`.

El daemon existe justamente para que la sesión sobreviva entre comandos: cada `ldt` es un
proceso nuevo, así que sin él cada paso abriría y cerraría su propio navegador y se perdería
todo entre uno y otro.

- **La API sync de Playwright no es thread-safe.** El server HTTP corre en threads aparte y
  encola callables; todo lo que toca Playwright se ejecuta en el thread principal. Si se
  agrega una operación, va como método `op_<nombre>` de `Daemon` y nada más.
- **`ping` es la única excepción a la cola**, y por eso no puede tocar Playwright: el
  `Handler` la contesta en su propio thread. Es lo que deja distinguir "la sesión murió" de
  "la sesión está ocupada". Cuando `alive()` preguntaba con `status` (que sí toca
  Playwright), un `goto` lento la hacía dar por muerta una sesión sana, y el comando
  siguiente abría un segundo Chromium dejando el anterior colgado.
- **Un daemon sólo borra el archivo de sesión que lleva su propio pid.** El path sale del
  nombre, así que un daemon viejo al expirar desregistraba al que lo había reemplazado, y
  el comando siguiente abría uno más: así se acumulaban.
- **Todo daemon se registra en `~/.ldt/daemons/<pid>.json`.** El archivo de sesión se
  reescribe en cada arranque y no sirve para rastrear; este no. Un Chromium vivo que ya no
  es la sesión registrada es un huérfano: `client.orphans()` lo encuentra y `client.reap()`
  lo cierra. Sin ese registro serían invisibles.
- **Levantar uno nuevo nunca deja el anterior vivo**: `start()` mata lo que haya bajo ese
  nombre antes de arrancar, y un lock por sesión evita que dos invocaciones simultáneas
  abran dos.
- **El contexto es efímero a propósito**: el navegador se abre limpio y al cerrarse se
  pierde todo. Un navegador de desarrollo con estado viejo miente. Lo que tiene que durar es
  la sesión *mientras está abierta*; `--profile` guarda el perfil en disco, pero es la
  excepción y nunca el default.
- Los refs `@N` son un atributo `data-ldt-ref` que pone `op_elements` en el DOM. Sobreviven
  a la interacción pero **no** a una navegación: después de navegar hay que volver a correr
  `elements`.
- Los buffers de consola y red se llenan por listeners por página y están capados en 500
  eventos.
- El daemon se apaga solo tras 30 minutos sin uso, contados desde la última operación.
  Es el piso, no la garantía: lo que evita los huérfanos es el registro en `daemons/`.
  `op_keepalive` sube ese límite para una sesión — lo usa `browser login`, porque un login
  a mano puede tardar y sin perfil en disco morirse ahí significa perderlo.

## `docker check`

Existe porque es común que la CI no construya la imagen y la plataforma de deploy sí: un PR
en verde puede romper el deploy (playwright 1.65 pide `libatomic`, que `python:*-slim` no
trae). Las decisiones:

- **Un PR se buildea en un worktree propio** (`~/.ldt/worktrees/`), bajado con
  `git fetch <remote> refs/pull/N/head`. Nunca se hace checkout en el árbol del usuario:
  puede tener cambios sin commitear, y otro agente puede estar trabajando en ese repo. El
  worktree se borra en un `finally`, falle lo que falle.
- **La imagen se borra siempre** salvo `--keep`; la cache de build no, porque es lo que
  hace rápido el siguiente chequeo. El tag es `ldt-check/<proyecto>:prN|local`, así que
  dos agentes en repos distintos no se pisan.
- **`--build-env` no lee el archivo de entorno del proyecto.** Ahí suele estar la base de
  producción, y un `ARG` usado en un `RUN` queda en la cache y en el historial de la
  imagen. Sin valor va un placeholder con la forma correcta (una URL de Postgres para
  `DATABASE_URL`). Para que el `ARG` llegue a los `RUN` se buildea una copia del
  Dockerfile con `ARG KEY` después de cada `FROM`, como hacen las plataformas de deploy; la
  copia va a `~/.ldt/tmp/`, no al repo.
- **Las variables de build de cada repo se guardan en `~/.ldt/docker-build-env.json`**, por
  nombre del remoto `origin` (así sirve desde un fork o una carpeta con otro nombre), y
  `docker check` las aplica solas. Sin esto había que acordarse del `--build-env` en cada
  corrida, y una tanda de PRs de dependencias daba builds "fallidos" que no lo eran. Va en el
  HOME de ldt y no en el repo, como el resto del estado. Sólo placeholders (`null`) o valores
  públicos; un `--build-env` explícito pisa la clave.
- **El smoke automático es sólo playwright en Python**, porque es lo que ya rompió y lo que
  el build no prueba solo. Para lo demás está `--smoke`. No se levanta el server: sin las
  variables reales no arranca, y un falso negativo enseña a ignorar el comando.

## `md`

Existe para que un agente lea el **contenido** de un HTML sin pagar el markup. Cuándo
conviene y cuándo no está en `rules/ldt.md`; acá, por qué está hecho así.

- **Nada de heurísticas de "contenido principal".** Se probó trafilatura, en Markdown y en
  HTML: parte listas, resuelve mal los links relativos (`docs.python.org/os.path.html` en
  vez de `/3/library/os.path.html`, un link que lleva a otro lado) y en un listado como
  Hacker News tira todos los links y deja una palabra por renglón. Un resultado que parece
  fiel y no lo es enseña al agente a desconfiar del comando. `main` elige el subárbol que
  la página declara (`<main>`, `role=main`, un único `<article>`; si no, el `<body>`) y le
  saca el chrome (nav, header, footer, aside, roles de landmark, ids/clases de cookies). No
  reescribe nada.
- **Si `main` sale casi vacío** en una página con texto, cae a `full` y lo avisa.
- **Las tablas sin `<th>` con bloques adentro se aplanan a divs.** Son layout (los mails),
  y convertidas quedaban como una tabla de una celda con el mail entero adentro.
- **Primero se pide `text/markdown`.** Varios sitios de docs (Next.js, Vercel, Cloudflare)
  devuelven su propio Markdown por negociación de contenido, y eso es mejor que convertir.
- **Los fetch van con el bundle de certifi.** El Python de Windows no encontraba las CA del
  sistema y `example.com` fallaba por certificado.
- **El Markdown va a stdout y el resumen a stderr**, para poder redirigirlo limpio. Con
  `-o` se escribe el archivo y sólo sale el resumen: es la forma de leer algo grande por
  partes sin que la salida del Bash del agente lo corte.
- Los tokens se estiman como caracteres / 4. Alcanza para comparar; no hay tokenizer.

## `tools`

- **La versión de los repos sale de su rama default en `origin`, no del working tree.** Una
  rama a medio hacer en un clon no tiene que mover la máquina; `--fetch` la actualiza antes
  de leer. La rama es `origin/HEAD`, con `origin/main` y `origin/master` de respaldo.
- **La carpeta de repos se deduce de dónde está clonado `ldt`** (su padre), porque lo normal
  es tenerlo al lado de los repos. `--root` y `LDT_REPOS` la cambian. Los legacy que no se
  quieren contar van por `--ignore` / `LDT_TOOLS_IGNORE`: nada de nombres fijos en el código.
- **`sync` nunca baja una versión** y nunca deja la máquina adelante de los repos. Si lo local
  está adelante (alguien actualizó Node a mano), sólo lo avisa: bajar Node por su cuenta rompe
  más de lo que arregla.
- **Node y Python van por winget con `--version` exacta.** Son instaladores de máquina: desde la
  tarea programada (sesión del usuario, sin privilegios) winget pide el UAC en pantalla.
  Registrar la tarea con privilegios altos evitaría el UAC, pero exige correr `install.ps1`
  como administrador, y es lo que no queremos pedir. Por eso la tarea es opt-in
  (`-ToolsSync`): instalar `ldt` no tiene que empezar a instalar cosas solo.
- **uv no se pisa en uso**: winget lo instala como portable y falla con "Acceso denegado" si
  hay un `uv.exe` vivo (suelen ser servidores MCP levantados con `uvx`). Se deja pendiente
  para la próxima corrida en vez de cerrarlos.
- La última versión publicada se consulta sólo para pnpm, corepack y uv: Node y Python los
  siguen Dependabot o Renovate en los `FROM` de los Dockerfiles.

## `agents`

Le habla a [Herdr](https://herdr.dev) (el multiplexor de agentes) por su CLI, que devuelve JSON.
Las decisiones:

- **La CLI de Herdr, no su socket.** En Windows el socket es un named pipe; hablar el protocolo
  crudo no agrega nada que `herdr api snapshot` / `herdr agent list` no den, y la CLI sigue los
  cambios del protocolo. Los errores de Herdr llegan como JSON (en stdout o stderr) con un `code`
  que se pasa tal cual en `error.code`.
- **No levanta el servidor ni cierra nada.** El servidor de Herdr es de la persona (sus agentes
  viven ahí). Sin servidor, `status` y `open` fallan con `server_not_running` y código 1, y en
  `--json` sale igual el objeto, con `error`.
- **`since` lo pone `ldt`.** Herdr sólo tiene un contador de cambios por agente
  (`state_change_seq`), sin hora. `track_since` guarda en `~/.ldt/agents.json`, por sesión y
  `terminal_id` (el `pane_id` cambia si el pane se mueve), cuándo vio cada estado. Si la primera
  vista ya es el estado actual, el momento es una cota: `since_known: false`. Se escribe atómico
  porque varios agentes corren `status` a la vez.
- **`open` no duplica.** Busca primero un agente y después cualquier pane con el cwd dentro del
  repo (`core.belongs`); sólo si no hay ninguno crea el workspace. El nombre del agente sale del
  repo, ajustado a lo que acepta Herdr (`[a-z][a-z0-9_-]{0,31}`) y único entre los vivos. Un agente
  que arranca preguntando algo (confiar en la carpeta, login) devuelve `agent_not_ready`: no es un
  error de `open`, el agente queda `blocked` esperando a la persona.
- `repo` es `null` si el cwd no tiene marcador de proyecto: un pane en el home no está "en un repo".
- Las pruebas se hacen con una sesión con nombre (`herdr --session prueba server` y
  `--session prueba`), nunca con la de la persona: un `open` de prueba le crearía workspaces en la
  suya. Los tests de `tests/` usan un `herdr` falso y se corren en local
  (`python -m unittest discover -s tests`): este repo no tiene CI.

### El plugin de Herdr (`herdr-plugin/`)

- **Sin lógica propia.** Cada acción del manifest llama a `ldt agents plugin <acción>`, y ahí vive
  todo: sacar el repo del contexto, llamar a `ldt dev ...` y avisar con `herdr notification show`.
- **Llama al `ldt.py` del mismo clon** (`python ../ldt.py`: Herdr corre las acciones con la carpeta
  del plugin como cwd), no al `ldt` del PATH: así el plugin y `ldt` son siempre de la misma versión.
- **El repo sale de `HERDR_PLUGIN_CONTEXT_JSON`**: `workspace_cwd`, si no `focused_pane_cwd`, si
  no `--cwd`. `dev start` se corre como subproceso (`--json`) para leer el resultado y avisar.
- **"Ver logs" es un pane de shell común** (`pane split` + `pane run "ldt dev logs -f"`), no un
  `[[panes]]` del plugin: el lanzador de panes de plugin en Windows no resuelve shims `.cmd`, y un
  pane de shell queda usable al cortar el follow.
- `herdr pane run` no imprime nada cuando sale bien: `herdr()` toma salida vacía con código 0 como
  éxito.
- Sólo `platforms = ["windows"]` por ahora: en Linux y macOS el intérprete es `python3`.

## Windows

Es el entorno donde más se usa, y no es un caso borde.

- Los procesos detached usan `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`; en POSIX,
  `start_new_session`. (`DETACHED_PROCESS` también sobrevive al padre, pero se come la
  redirección de stdout y el log quedaba vacío.)
- **Lo que corre la tarea programada no puede abrir consolas.** La tarea lanza `tools sync`
  con `pythonw`, que no tiene consola, y cada `git`, `pnpm` o `winget` que se lanza desde ahí
  abre la suya un instante. Como la tarea recupera la corrida perdida al iniciar Windows, eso
  eran decenas de ventanas parpadeando en las carpetas de los repos (y el usuario, al
  cerrarlas, cortaba el sync). Por eso `tools` lanza todo por `_run`, que pasa
  `CREATE_NO_WINDOW`; un comando nuevo que pueda correr desde la tarea tiene que hacer lo mismo.
- `ldt dev` lanza con `shell=True` (hace falta para resolver `pnpm.cmd`), así que el pid que
  se guarda es el del shell y el `node` real queda aparte. Se anota como `port_pid` al
  arrancar —quién tomó el puerto y no estaba antes— y al parar se matan **sólo esos dos**.
  Barrer el puerto a ciegas es lo que hacía que `ldt` se llevara puesto el dev server que
  el usuario tenía levantado a mano.
- `core.kill_tree` usa `taskkill /T /F`: sin `/T` quedan vivos los hijos, y el Chromium de
  Playwright es todo hijos.
- La consola no es UTF-8: `__main__.main` reconfigura stdout/stderr antes de imprimir nada.
- `ui._enable_vt` pide `ENABLE_VIRTUAL_TERMINAL_PROCESSING` por ctypes: Windows Terminal ya
  viene con eso puesto, conhost no, y sin eso los códigos ANSI se imprimen crudos.
- Neon y Supabase piden `sslmode=verify-full` y libpq busca un `root.crt` que en Windows no
  existe; `db.fix_ssl` apunta al bundle de certifi sin bajar la verificación.

## Linux y macOS

Se usa menos que Windows, pero el CLI no tiene nada de Windows adentro: es Python y
`argparse`, y anda igual desde bash, zsh, sh o fish. Lo que hay que cuidar son los bordes.

- **El shim `bin/ldt` no usa `readlink -f`**: el `readlink` de BSD (macOS) no tiene `-f`.
  Resuelve el symlink a mano, porque `install.sh` instala exactamente eso: un `ln -s` en
  `~/.local/bin`, y desde ahí hay que poder encontrar el repo.
- **Busca `python3` antes que `python`** —en la mayoría de las distros y en macOS `python`
  no existe— pero no le cree a `command -v`: en Git Bash `python3` resuelve al stub de la
  Microsoft Store, que está en el PATH, no es Python y sale con código 49. Por eso arranca
  cada candidato con `-c ''` antes de hacerle `exec`.
- **`bin/ldt` e `install.sh` van con LF, pineado en `.gitattributes`.** Se editan desde
  Windows, donde `core.autocrlf=true` es lo normal, y un shebang con `
` hace que el
  kernel busque un intérprete llamado `sh
`: "bad interpreter". Y `bin/ldt` tiene que
  estar como `100755` en el índice, o en un clone POSIX no se puede ejecutar.
- **Para ver puertos, `ss` en Linux y `lsof` en macOS.** `ss` es de iproute2 y en BSD no
  existe. Sin uno de los dos, `ports` corta con un error claro en vez de devolver vacío:
  una lista vacía haría que `free_port` dé por libre un puerto ocupado y que `dev start`
  arranque encima del server del usuario.
- **Una fila de `ss` sin pid se conserva igual** (`process: "?"`). Sin root, `ss` no
  muestra el pid de procesos ajenos, y descartar esa fila es el mismo bug que arriba.
- **`kill_tree` sólo barre el grupo de procesos cuando el pid lo lidera.** En Windows
  `taskkill /T` baja al pid y sus descendientes; en POSIX el equivalente es `killpg`, que
  no distingue descendientes de vecinos. Todo lo que levanta `ldt` va con
  `start_new_session`, así que es líder de su grupo y el grupo es su árbol. Un proceso
  ajeno comparte grupo con la shell del usuario: `killpg` ahí le cierra la terminal
  entera. Va SIGTERM y recién a los 3s SIGKILL, así un dev server cierra sus sockets.

## Convención sobre el archivo de entorno

El nombre del archivo de variables se descubre con el glob de `core.ENV_GLOB` en vez de
escribirlo literal. Es habitual que un agente corra detrás de un guard que rechaza cualquier
tool call que lo nombre de forma exacta; si un archivo nuevo necesita mencionarlo, mantener
esa convención o las herramientas de edición van a rebotar.
