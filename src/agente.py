import json
import sys
import time
from datetime import datetime
from pathlib import Path

from completar import completar
from formato import construir_prompt, leer_respuesta
from notas import HERRAMIENTAS, TITULO, Notas

# Herramienta propia (extra), añadida a las de la aplicación de notas sin modificar notas.py.
# Motivo: sin ella, al pedir "renombra compra a supermercado" el modelo intentaba borrar la nota
# antes de copiarla (solo la confirmación evitó perder el contenido).
HERRAMIENTAS_PROPIAS = [
    {"name": "renombrar_nota",
     "description": "Cambia el título de una nota conservando su contenido. Úsala para renombrar, "
                    "en lugar de crear una nota nueva y borrar la antigua.",
     "parameters": {"type": "object",
                    "properties": {"titulo": TITULO,
                                   "nuevo_titulo": {"type": "string", "description": "Nuevo título de la nota."}},
                    "required": ["titulo", "nuevo_titulo"]}},
]
HERRAMIENTAS_AGENTE = HERRAMIENTAS + HERRAMIENTAS_PROPIAS

# Instrucciones del asistente: van al final del turno de sistema, tras las herramientas
INSTRUCCIONES = """Eres un asistente que gestiona las notas del usuario. Las notas son archivos de texto.
- Usa las herramientas para consultar o modificar las notas. Nunca inventes el contenido de una nota: léela antes de hablar de ella.
- Si la petición no necesita ninguna nota (un saludo, una pregunta general), contesta directamente sin usar herramientas.
- Si una nota no existe, dilo claramente. No la crees si el usuario no lo ha pedido.
- Para cambiar el título de una nota usa renombrar_nota.
- crear_nota reemplaza todo el contenido: para añadir algo a una nota existente, léela primero y escribe el texto completo.
- Si una herramienta devuelve un error, corrige la llamada o explica el problema al usuario.
- Contesta en el idioma del usuario y de forma breve."""

MAX_PASOS = 6                                         # pasos (llamadas al modelo) por petición
PARADAS = ("</tool_call>", "<|im_end|>", "<|im_start|>")  # cortamos al pedir una herramienta o al acabar su turno
CAMBIAN_NOTAS = ("crear_nota", "borrar_nota", "renombrar_nota")


def describir(nombre, argumentos):
    """leer_nota(titulo='compra'): para los avisos del terminal."""
    return f"{nombre}({', '.join(f'{k}={v!r}' for k, v in argumentos.items())})"


class Agente:
    def __init__(self, carpeta, confirmar, avisar):

        self.notas = Notas(carpeta)
        self.confirmar = confirmar  # confirmar(pregunta): True / False
        self.avisar = avisar        # avisar("pensando"), avisar("usando leer_nota(titulo='compra')"), etc
        self.mensajes = [{"role": "system", "content": INSTRUCCIONES}]   # se mantiene entre peticiones

    def pregunta_confirmacion(self, nombre, argumentos):
        """Devuelve la pregunta si la acción es difícil de deshacer, o None si no hace falta confirmar."""
        titulo = argumentos.get("titulo", "")
        if nombre == "borrar_nota":
            return f'¿Borrar la nota "{titulo}"? No se puede deshacer.'
        if nombre == "crear_nota":
            try:
                existe = self.notas.existe(titulo)
            except ValueError:          # título inválido: la propia herramienta dará el error
                return None
            if existe:
                return f'La nota "{titulo}" ya existe y se reemplazará todo su contenido. ¿Continuar?'
        return None

    def renombrar_nota(self, titulo, nuevo_titulo):
        """Herramienta propia: copia el contenido al título nuevo y, solo después, borra el antiguo.
        Si el título nuevo ya existe, no reemplaza nada: así no hace falta pedir confirmación."""
        texto = self.notas.leer_nota(titulo)              # error si la nota no existe
        if self.notas.existe(nuevo_titulo):
            raise ValueError(f'no se puede renombrar "{titulo}" a "{nuevo_titulo}" porque ya existe otra nota '
                             f'llamada "{nuevo_titulo}". No se ha cambiado nada')
        self.notas.crear_nota(nuevo_titulo, texto)
        self.notas.borrar_nota(titulo)
        return f'Nota "{titulo}" renombrada a "{nuevo_titulo}".'

    def ejecutar(self, nombre, argumentos):
        """Ejecuta la herramienta (de la aplicación o propia). Los errores se devuelven como texto al modelo."""
        destino = self if nombre in (h["name"] for h in HERRAMIENTAS_PROPIAS) else self.notas
        try:
            return getattr(destino, nombre)(**argumentos), True
        except ValueError as e:
            return f"Error: {e}", False

    def turno(self, peticion):

        self.mensajes.append({"role": "user", "content": peticion})
        traza = []
        vistas = set()      # llamadas ya hechas en esta petición
        cambios = 0         # cuántas veces han cambiado las notas en esta petición

        for paso in range(1, MAX_PASOS + 1):

            # 1. Traducir la conversación al formato del modelo y pedirle que continúe
            self.avisar("pensando")
            prompt = construir_prompt(self.mensajes, HERRAMIENTAS_AGENTE)
            salida = completar(prompt, stop=PARADAS)
            lectura = leer_respuesta(salida["texto"], HERRAMIENTAS_AGENTE)
            registro = {"paso": paso, "prompt": prompt, "salida_modelo": salida["texto"],
                        "motivo": salida["motivo"], "parada": salida["parada"], "tokens": salida["tokens"],
                        "ms": round(salida["ms"]), "lectura": lectura}
            traza.append(registro)

            # 2. Respuesta final: termina la petición
            if lectura["tipo"] == "final":
                respuesta = lectura["texto"] or "(el modelo no ha devuelto ninguna respuesta)"
                self.mensajes.append({"role": "assistant", "content": respuesta})
                if salida["motivo"] == "limite":
                    respuesta += "\n  [aviso: la respuesta se ha cortado por el límite de tokens]"
                return respuesta, traza

            # 3. El modelo ha pedido una herramienta: guardamos su llamada en la conversación
            nombre, argumentos = lectura.get("name"), lectura.get("arguments", {})
            if nombre:
                self.mensajes.append({"role": "assistant", "content": lectura["texto"],
                                      "tool_calls": [{"name": nombre, "arguments": argumentos}]})
            else:   # tan mal escrita que no se sabe qué herramienta es: se guarda tal cual la escribió
                self.mensajes.append({"role": "assistant", "content": salida["texto"] + "</tool_call>"})

            # 4. Llamada incorrecta: no se ejecuta, el error vuelve al modelo
            if lectura["tipo"] == "error":
                self.avisar(f"llamada incorrecta: {lectura['error']}")
                resultado = f"Error: {lectura['error']}"

            else:
                # 5. Repetición: misma llamada, mismos argumentos y nada ha cambiado desde entonces
                clave = (nombre, json.dumps(argumentos, sort_keys=True, ensure_ascii=False), cambios)
                if clave in vistas:
                    aviso = (f"He parado la petición: el modelo ha repetido {describir(nombre, argumentos)} "
                             f"sin que haya cambiado nada.")
                    self.avisar("repetición detectada")
                    self.mensajes.append({"role": "tool", "content": "Error: llamada repetida, petición detenida."})
                    self.mensajes.append({"role": "assistant", "content": aviso})
                    registro["resultado"] = "repetición detectada: no se ejecuta"
                    return aviso, traza
                vistas.add(clave)

                # 6. Confirmación antes de las acciones difíciles de deshacer
                pregunta = self.pregunta_confirmacion(nombre, argumentos)
                confirmado = True
                if pregunta:
                    self.avisar("esperando confirmación")
                    confirmado = self.confirmar(pregunta)
                    registro["confirmacion"] = {"pregunta": pregunta, "respuesta": confirmado}

                # 7. Ejecución
                if not confirmado:
                    resultado = ("Cancelado: el usuario ha respondido que no y la acción NO se ha ejecutado. "
                                 "Díselo al usuario hablándole de tú, sin repetir este mensaje.")
                else:
                    self.avisar(f"usando {describir(nombre, argumentos)}")
                    resultado, ok = self.ejecutar(nombre, argumentos)
                    if ok and nombre in CAMBIAN_NOTAS:
                        cambios += 1

            # 8. El resultado (o el error) vuelve al modelo y se repite el ciclo
            registro["resultado"] = resultado
            self.mensajes.append({"role": "tool", "content": resultado})

        aviso = f"He parado la petición: se ha llegado al máximo de {MAX_PASOS} pasos sin una respuesta final."
        self.avisar("límite de pasos")
        self.mensajes.append({"role": "assistant", "content": aviso})
        return aviso, traza


def main():

    carpeta = sys.argv[1] if len(sys.argv) > 1 else "mis_notas"

    trazas = Path("trazas")

    trazas.mkdir(exist_ok=True)

    def confirmar(pregunta):
        return input(f"  {pregunta} (s/n) ").strip().lower() in ("s", "si", "sí", "y", "yes")

    agente = Agente(carpeta, confirmar, avisar=lambda estado: print(f"  [{estado}]"))

    print(f'Notes assistant on folder "{carpeta}". Empty line to quit.')

    while True:

        try:
            peticion = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not peticion:
            break

        inicio = time.perf_counter()

        try:
            respuesta, traza = agente.turno(peticion)

        except (ConnectionError, RuntimeError) as e:

            print(f"  [error] {e}")
            continue

        segundos = time.perf_counter() - inicio

        print(respuesta)

        print(f"  ({segundos:.1f} s)")

        nombre = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json"
        registro = {"peticion": peticion, "respuesta": respuesta, "segundos": round(segundos, 2), "traza": traza}

        (trazas / nombre).write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
