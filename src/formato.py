"""Traductor y lector del formato de Qwen3.5-2B.

Reproduce en Python lo que hace su plantilla de chat (chat_template.jinja), que se ha usado
solo como documentación. La conversación es una lista de mensajes:

    {"role": "system",    "content": "instrucciones del asistente"}            (siempre el primero)
    {"role": "user",      "content": "petición del usuario"}
    {"role": "assistant", "content": "texto del modelo",
                          "tool_calls": [{"name": "leer_nota", "arguments": {"titulo": "compra"}}]}
    {"role": "tool",      "content": "resultado (o error) de la herramienta"}
"""
import json
import re

from validar import validar

# Instrucciones que la plantilla añade tras la lista de herramientas (copiadas literalmente de ella)
INSTRUCCIONES_LLAMADA = (
    "\n\nIf you choose to call a function ONLY reply in the following format with NO suffix:\n\n"
    "<tool_call>\n<function=example_function_name>\n<parameter=example_parameter_1>\nvalue_1\n</parameter>\n"
    "<parameter=example_parameter_2>\nThis is the value for the second parameter\nthat can span\nmultiple lines\n"
    "</parameter>\n</function>\n</tool_call>\n\n<IMPORTANT>\nReminder:\n"
    "- Function calls MUST follow the specified format: an inner <function=...></function> block must be nested "
    "within <tool_call></tool_call> XML tags\n"
    "- Required parameters MUST be specified\n"
    "- You may provide optional reasoning for your function call in natural language BEFORE the function call, "
    "but NOT after\n"
    "- If there is no function call available, answer the question like normal with your current knowledge and "
    "do not tell the user about function calls\n</IMPORTANT>")

# Apertura del turno del modelo con el bloque <think> vacío: le pedimos que conteste sin razonar
ABRIR_ASISTENTE = "<|im_start|>assistant\n<think>\n\n</think>\n\n"


def turno_sistema(instrucciones, herramientas):
    """Turno de sistema: herramientas en JSON (una por línea), instrucciones de la plantilla y las nuestras."""
    texto = "<|im_start|>system\n# Tools\n\nYou have access to the following functions:\n\n<tools>"
    for h in herramientas:
        texto += "\n" + json.dumps({"type": "function", "function": h}, ensure_ascii=False)
    texto += "\n</tools>" + INSTRUCCIONES_LLAMADA
    if instrucciones.strip():
        texto += "\n\n" + instrucciones.strip()
    return texto + "<|im_end|>\n"


def escribir_llamada(llamada, primera, hay_texto_antes):
    """Una llamada en el formato XML de Qwen: <tool_call><function=...><parameter=...>...</tool_call>."""
    if not primera:
        texto = "\n<tool_call>\n"            # llamadas seguidas en el mismo turno: separadas por un salto
    elif hay_texto_antes:
        texto = "\n\n<tool_call>\n"          # si el modelo escribió algo antes de llamar
    else:
        texto = "<tool_call>\n"
    texto += f"<function={llamada['name']}>\n"
    for clave, valor in llamada["arguments"].items():
        if isinstance(valor, (dict, list)):  # la plantilla escribe objetos y listas en JSON
            valor = json.dumps(valor, ensure_ascii=False)
        texto += f"<parameter={clave}>\n{valor}\n</parameter>\n"
    return texto + "</function>\n</tool_call>"


def construir_prompt(mensajes, herramientas):
    """Convierte la conversación completa en el texto exacto que espera Qwen3.5-2B."""
    if not mensajes or mensajes[0]["role"] != "system":
        raise ValueError("la conversación debe empezar por el mensaje de sistema")

    partes = [turno_sistema(mensajes[0]["content"], herramientas)]

    # Como en la plantilla: los turnos del modelo DESPUÉS de la última petición llevan <think> vacío;
    # los de peticiones anteriores (historial) no.
    ultima_peticion = max(i for i, m in enumerate(mensajes) if m["role"] == "user")

    for i, m in enumerate(mensajes[1:], start=1):
        rol, contenido = m["role"], m.get("content", "").strip()

        if rol == "user":
            partes.append(f"<|im_start|>user\n{contenido}<|im_end|>\n")

        elif rol == "assistant":
            texto = ABRIR_ASISTENTE if i > ultima_peticion else "<|im_start|>assistant\n"
            texto += contenido
            for j, llamada in enumerate(m.get("tool_calls", [])):
                texto += escribir_llamada(llamada, primera=(j == 0), hay_texto_antes=bool(contenido))
            partes.append(texto + "<|im_end|>\n")

        elif rol == "tool":
            # Los resultados van en un turno de usuario; si hay varios seguidos, en el MISMO turno
            anterior = mensajes[i - 1]["role"]
            siguiente = mensajes[i + 1]["role"] if i + 1 < len(mensajes) else None
            texto = "" if anterior == "tool" else "<|im_start|>user"
            texto += f"\n<tool_response>\n{contenido}\n</tool_response>"
            if siguiente != "tool":
                texto += "<|im_end|>\n"
            partes.append(texto)

        else:
            raise ValueError(f"rol desconocido: {rol}")

    partes.append(ABRIR_ASISTENTE)   # dejamos abierto el turno del modelo para que continúe
    return "".join(partes)


# ---------------------------------------------------------------------------
# Lectura de lo que escribe el modelo
# ---------------------------------------------------------------------------
FUNCION = re.compile(r"<function=([^>\n]*)>")
PARAMETRO = re.compile(r"<parameter=([^>\n]*)>\n?(.*?)\n?</parameter>", re.DOTALL)


def _convertir(valor, tipo):
    """Los valores llegan como texto. Si la herramienta espera otro tipo (número, lista...), se intenta leer como JSON."""
    if tipo in (None, "string"):
        return valor
    try:
        return json.loads(valor)
    except json.JSONDecodeError:
        return valor          # se deja como texto; validar() avisará del tipo incorrecto


def leer_respuesta(texto, herramientas):
    """Decide si el modelo ha contestado al usuario o ha pedido una herramienta.

    Devuelve un diccionario:
      {"tipo": "final",   "texto": respuesta}
      {"tipo": "llamada", "texto": texto_previo, "name": ..., "arguments": {...}}
      {"tipo": "error",   "texto": texto_previo, "error": "por qué no se puede ejecutar", ...}
    """
    if "<tool_call>" not in texto:
        # Respuesta final. Si el modelo ha escrito un bloque <think> por su cuenta, se quita.
        if "</think>" in texto:
            texto = texto.split("</think>")[-1]
        return {"tipo": "final", "texto": texto.strip()}

    previo, cuerpo = texto.split("<tool_call>", 1)
    previo = previo.strip()

    funcion = FUNCION.search(cuerpo)
    if not funcion or not funcion.group(1).strip():
        return {"tipo": "error", "texto": previo,
                "error": "llamada mal escrita: falta <function=NOMBRE>. Usa el formato indicado."}
    nombre = funcion.group(1).strip()

    parametros = PARAMETRO.findall(cuerpo)
    if cuerpo.count("<parameter=") != len(parametros):
        return {"tipo": "error", "texto": previo, "name": nombre, "arguments": {},
                "error": "llamada mal escrita: algún <parameter=...> no está cerrado con </parameter>."}

    esquemas = {h["name"]: h["parameters"]["properties"] for h in herramientas}
    propiedades = esquemas.get(nombre, {})
    argumentos = {clave.strip(): _convertir(valor, propiedades.get(clave.strip(), {}).get("type"))
                  for clave, valor in parametros}

    error = validar(nombre, argumentos, herramientas)
    if error:
        return {"tipo": "error", "texto": previo, "name": nombre, "arguments": argumentos, "error": error}
    return {"tipo": "llamada", "texto": previo, "name": nombre, "arguments": argumentos}
