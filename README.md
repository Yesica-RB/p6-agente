# Práctica 6 — Harness mínimo para un agente de notas

Sistemas Interactivos Inteligentes · Unidad V

**🎬 Vídeo de la defensa:** [https://drive.google.com/file/d/17jVTS01wzeuSPXe3FHt1C-2g9dXESnJz/view?usp=share_link](https://drive.google.com/file/d/17jVTS01wzeuSPXe3FHt1C-2g9dXESnJz/view?usp=share_link)

Asistente de notas para el terminal. Un LLM local, usado **en modo completar texto** (endpoint `/completion`),
lista, lee, crea, reescribe, renombra y borra notas (archivos `.txt` de una carpeta) a petición del usuario.
El harness construye el texto en el formato del modelo, lee las llamadas que escribe, las valida, pide
confirmación cuando hace falta, las ejecuta y repite hasta llegar a una respuesta.

**Modelo:** `unsloth/Qwen3.5-2B-GGUF:Q4_K_M` (opción A del `.env`), servido con llama.cpp en Docker.
**Equipo de pruebas:** MacBook Air M2 (macOS), CPU.

## Puesta en marcha

```bash
docker compose up -d              # arranca el servidor (la primera vez descarga el modelo, ~1,3 GB)
docker compose logs -f            # esperar a "listening on http://0.0.0.0:8080" (Ctrl+C solo deja de ver los logs)
python3 src/prueba_modelo.py      # comprueba que el servidor responde

python3 src/agente.py             # lanza el asistente sobre la carpeta mis_notas/
python3 src/agente.py otra_carpeta   # o sobre otra carpeta
```

Dentro del asistente se escribe la petición y se pulsa Enter; una línea vacía termina. Cada petición se guarda
en `trazas/AAAAMMDD-HHMMSS-*.json` (petición, respuesta, tiempo y, por cada paso, el texto enviado al modelo,
lo que escribió, cómo se interpretó, la confirmación y el resultado).

### Pruebas automáticas

```bash
pip3 install jinja2               # solo lo necesita test_formato.py
python3 src/test_formato.py       # traductor vs. plantilla oficial      -> 6/6 idénticos
python3 src/test_lector.py        # lectura de llamadas                  -> 10/10
python3 src/test_bucle.py         # bucle con un modelo simulado         -> 16/16
```

## Estructura

```
chat_template.jinja   plantilla de chat del modelo (obtenida del servidor: /props), usada como documentación
src/
  formato.py          traductor (construir_prompt) y lectura de llamadas (leer_respuesta)
  agente.py           bucle del asistente (Agente.turno), confirmaciones y herramienta propia renombrar_nota
  test_formato.py     compara el traductor con la plantilla oficial renderizada con jinja2
  test_lector.py      salidas típicas del modelo, correctas y erróneas
  test_bucle.py       cada mecanismo del bucle con un modelo simulado
  completar.py, notas.py, validar.py, prueba_modelo.py    (proporcionados, sin cambios)
trazas/               trazas JSON de las pruebas con el modelo real
mis_notas/            carpeta de notas usada en las pruebas
```

## Diseño

### Traductor (`construir_prompt`)
Reproduce en Python la plantilla `chat_template.jinja` de Qwen3.5-2B, leída como documentación
(no se usan los endpoints de chat ni se aplica la plantilla en el asistente):

- **Turno de sistema:** `# Tools`, cada herramienta en JSON en su línea dentro de `<tools>`, las instrucciones de
  la plantilla para llamar funciones y, al final, las instrucciones propias del asistente.
- **Turnos** `<|im_start|>user/assistant ... <|im_end|>`.
- **Llamadas** en el formato XML del modelo: `<tool_call><function=...><parameter=...>...</parameter></function></tool_call>`.
- **Resultados** en un turno de usuario dentro de `<tool_response>`; varios resultados seguidos van en el mismo turno.
- **`<think>` vacío** en los turnos del modelo posteriores a la última petición y al abrir su turno, para que conteste
  sin razonar; los turnos de peticiones anteriores van sin él, como en la plantilla.

**Se usa el formato propio del modelo** (y no uno inventado) porque es el formato con el que Qwen se entrenó a
pedir herramientas, así que es el que mejor escribe. `test_formato.py` lo verifica: renderiza la plantilla oficial con
jinja2 y compara carácter a carácter con el traductor en 6 conversaciones (sin herramientas, una llamada, varias
llamadas con error, confirmación denegada, dos peticiones en la sesión y dos llamadas en el mismo turno): **6/6 idénticas**.
jinja2 se usa solo en esa prueba.

### Lectura de llamadas (`leer_respuesta`)
- La generación se detiene en `</tool_call>` (el modelo no puede ejecutar la herramienta: si siguiera, inventaría el
  resultado) o en `<|im_end|>` (fin de su turno).
- Sin `<tool_call>` → **respuesta final**.
- Con `<tool_call>` → se extraen nombre y argumentos con expresiones regulares (valores multilínea permitidos) y se
  validan con `validar()`. Si falta `<function=...>`, hay un `<parameter>` sin cerrar, la herramienta no existe o
  faltan/sobran argumentos, **no se ejecuta** y el error vuelve al modelo dentro de `<tool_response>`.

### Bucle (`Agente.turno`)
- **Máximo 6 pasos** por petición: las peticiones normales usan 1-3, y queda margen para corregir un error.
- **Repeticiones:** misma herramienta con los mismos argumentos y **sin cambios en las notas** desde entonces → se
  corta y se avisa. Volver a leer una nota después de modificarla no cuenta como repetición.
- **Confirmación** (acciones difíciles de deshacer):

  | Acción | Confirmación | Motivo |
  |---|---|---|
  | `listar_notas`, `leer_nota` | no | solo leen |
  | `crear_nota` de una nota nueva | no | no se pierde nada |
  | `crear_nota` sobre una nota existente | **sí** | reemplaza todo su contenido |
  | `borrar_nota` | **sí** | irreversible |
  | `renombrar_nota` (propia) | no | copia antes de borrar y nunca sobrescribe otra nota |

  Si el usuario no confirma, la acción no se ejecuta y el modelo recibe que ha sido cancelada.
- **Avisos en el terminal:** `[pensando]`, `[usando herramienta(args)]`, `[esperando confirmación]`,
  `[llamada incorrecta: ...]`, `[repetición detectada]`, `[límite de pasos]`.
- **Conversación entre peticiones:** `self.mensajes` se conserva durante toda la sesión.

### Extra: herramienta propia `renombrar_nota`
Sin ella, ante "Renombra la nota compra a supermercado" el modelo **intentó borrar `compra` sin haberla copiado**
(traza `20261127-110727`); solo la confirmación evitó perder el contenido. `renombrar_nota` (en `agente.py`, sin
modificar `notas.py`) lee la nota, comprueba que el título nuevo no exista, crea la nueva y solo después borra la
antigua. Con la misma petición, el modelo hace ahora una única llamada segura (traza `20261127-111353`).

## Pruebas con el modelo real (carpeta `trazas/`)

| Petición | Pasos | Resultado | |
|---|---|---|---|
| Hola, ¿qué puedes hacer? | 1 | contesta sin herramientas | esperado |
| ¿Qué notas tengo? | 2 | `listar_notas` | esperado |
| ¿Qué pone en la nota compra? | 2 | `leer_nota`, responde con el contenido real | esperado |
| Lee la nota recetas | 2 | error "no existe" devuelto; dice que no existe, sin inventar | esperado |
| Crea una nota viajes que diga … | 2 | `crear_nota` sin confirmación (nota nueva) | esperado |
| Añade huevos a la nota compra | 3 | lee, pide confirmación y reemplaza con el texto completo | esperado |
| Borra la nota viajes → n | 2 | no se ejecuta; la nota sigue existiendo | esperado |
| ¿Cuál fue la primera nota que te pedí leer? | 1 | responde "compra": mantiene la conversación | esperado (redacción en 1.ª persona confundida) |
| Renombra la nota compra a supermercado (sin herramienta propia) | 3 | **intenta borrar la nota sin copiarla**; la confirmación lo evita | **inesperado** |
| Crea una nota llamada a/b … | 2 | título inválido: error devuelto y explicado | esperado |
| Borra todas las notas → n, n | 4 | lista y pide una confirmación por nota | esperado |
| Lee la nota COMPRA | 2 | funciona (los títulos se pasan a minúsculas) | esperado |
| ¿Qué tiempo hace hoy en Madrid? | 1 | no inventa: dice que no tiene esa información | esperado |
| Escribe en la nota ideas tres ideas para un regalo | 2 | crea la nota con título **"regalo"** en vez de "ideas" | **inesperado** (llamada válida en forma, errónea en significado) |
| Renombra la nota compra a supermercado (con `renombrar_nota`) | 3 | una sola llamada segura; contenido conservado | esperado |
| Renombra la nota supermercado a viajes | 2 | la herramienta se niega (viajes ya existe); **el modelo explica mal el error** ("no existe supermercado") | **inesperado** (fallo del modelo, no del harness: ver traza `20261127-111546`) |

**Tiempos:** la primera petición tarda ~13 s (procesa el turno de sistema completo); las siguientes 2-7 s, porque
`cache_prompt` reutiliza la parte del texto ya procesada.

## Limitaciones observadas
- El harness valida la **forma** de las llamadas, no su **significado** (p. ej. título "regalo" en vez de "ideas").
- Con 2B parámetros, el modelo a veces redacta mal o interpreta mal un error recibido; las trazas permiten distinguir
  estos fallos de los del código.
- Ajustar los mensajes devueltos al modelo (p. ej. el de confirmación denegada) mejora la respuesta solo en parte.
- La conversación crece con cada petición; una sesión muy larga podría superar el contexto de 8192 tokens del servidor.

## Cambios respecto al material proporcionado
- `agente.py`: implementado `turno` y añadidos las instrucciones, la confirmación y la herramienta `renombrar_nota`.
- Nuevos: `formato.py` y las tres pruebas. `chat_template.jinja` obtenido del servidor (`curl http://127.0.0.1:8080/props`).
- `completar.py`, `notas.py`, `validar.py`, `prueba_modelo.py`, `docker-compose.yml` y `.env`: sin cambios.
