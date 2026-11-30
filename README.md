# FIDELIS-Copiare

**FIDELIS-Copiare** es una aplicación de escritorio para copiar archivos y carpetas verificando que no haya errores en la transferencia mediante comparación de hash.

## Características principales

* **Verificación de integridad:** Comprueba cada archivo copiado usando **XXHASH**, **SHA-256** o **CRC32**.
* **Copia multihilo:** Permite elegir entre 1, 2, 4 u 8 hilos en paralelo.
* **Selección múltiple:** Permite agregar archivos sueltos o varias carpetas a la vez.
* **Control de conflictos:** Si un archivo ya existe en el destino, permite reemplazarlo, omitirlo o conservar ambos.
* **Pausa y reanudación:** Guarda el progreso en `session_state.json` para continuar una copia interrumpida y espera automáticamente si se corta una ruta de red.
* **Reporte CSV:** Al finalizar, guarda un informe detallado (`Reporte_Copia_AAAAMMDD_HHMMSS.csv`) en la carpeta de destino.

## Requisitos e instalación

* **Python 3.10 o superior** (Windows, Linux o macOS).

1. Cloná o descargá este repositorio.
2. Instalá las dependencias desde la carpeta del programa:

```bash
pip install -r requirements.txt

```

> **Recomendado (opcional):** podés crear un entorno virtual antes de instalar para no mezclar paquetes con el sistema:
> ```bash
> python -m venv .venv
> # Windows: .venv\Scripts\activate
> # Linux / macOS: source .venv/bin/activate
> pip install -r requirements.txt
> 
> ```


## Cómo usarlo

1. Ejecutá el programa:
```bash
python FIDELIS-Copiare.py

```


2. Hacé clic en **+ Agregar Archivos** o **+ Agregar Carpeta** para elegir qué copiar.
3. Hacé clic en **Seleccionar Destino** para elegir dónde guardarlo.
4. Elegí el algoritmo de **Hash** y la cantidad de **Hilos**.
5. Presioná **Iniciar / Reanudar** y confirmá la operación.

## Licencia y avisos de terceros

Este software se distribuye bajo la licencia **GNU GPLv3**. Consultá `LICENSE.txt` y `THIRD-PARTY-NOTICES.txt` para más detalles.
