# FIDELIS-Copiare

**FIDELIS-Copiare** es una aplicación de escritorio con interfaz gráfica (GUI) desarrollada en Python y CustomTkinter. Está diseñada para realizar copias masivas de archivos y carpetas garantizando la integridad de los datos transferidos mediante la verificación por suma de comprobación (Hash).

---

## 🔬 Características Principales

* **Verificación de Integridad Multi-algoritmo:** 
  * **XXHASH:** Algoritmo de alta velocidad (disponible si la librería `xxhash` está instalada).
  * **SHA-256:** Máxima seguridad y precisión criptográfica.
  * **CRC32:** Verificación ultrarrápida para grandes volúmenes de datos.
  * Fallback automático a **MD5** en caso de contingencia.
* **Procesamiento Multihilo:** Soporte configurable para trabajar con 1, 2, 4 u 8 hilos en paralelo, optimizando la tasa de transferencia en procesadores multinúcleo.
* **Gestión de Conflictos Pre-vuelo (Preflight):** Detección automática de archivos duplicados antes de iniciar el proceso, permitiendo:
  * Reemplazar el archivo en destino.
  * Omitir (*Skip*) el archivo.
  * Conservar ambos (renombrando automáticamente con sufijo numérico).
* **Confirmación Previa y Seguridad:** 
  * Diálogo modal de resumen antes de iniciar el proceso, indicando la lista completa de archivos a copiar, directorio destino, hilos y algoritmo elegido.
  * Diálogo de confirmación ante la cancelación manual para evitar pérdida accidental de progreso.
* **Resumen y Reanudación de Sesión:** Persistencia de estado en `session_state.json`. Si el proceso se interrumpe o la app se cierra, se detecta la sesión previa y se permite reanudar desde el último bloque copiado.
* **Reportes Automáticos en CSV:** Generación de un reporte detallado (`reporte_copia_TIMESTAMP.csv`) en la carpeta de destino con las rutas completas, tamaños, estados y sumas de verificación de origen y destino.
* **Interfaz Moderna y Oscura:** Desarrollada sobre CustomTkinter con sistema de registros (*logs*) codificados por color y tooltips explicativos en cada control.

---

## 🛠️ Requisitos e Instalación

### Requisitos del sistema
* Python 3.8 o superior.
* Sistema Operativo: Windows, macOS o Linux.

### Dependencias requeridas
Instalá las dependencias necesarias ejecutando:

```
pip install customtkinter
```

### Dependencias opcionales (Recomendado)

Para habilitar el soporte del algoritmo **XXHASH** (recomendado por su alta velocidad de procesamiento):

```
pip install xxhash
```

---

## 🚀 Uso de la Aplicación

1. **Ejecutar la aplicación:**

```
python nombre_del_archivo.py
```


2. **Seleccionar Origen:**
* Hacé clic en **"+ Agregar Archivos"** para seleccionar elementos individuales, o en **"+ Agregar Carpeta"** para incluir un directorio completo (con estructura recursiva).


3. **Seleccionar Destino:**
* Hacé clic en **"Seleccionar Destino"** y elegí la carpeta donde se depositarán los archivos.


4. **Configurar Parámetros:**
* Seleccioná el algoritmo de validación de Hash en el menú desplegable.
* Elegí la cantidad de hilos de ejecución paralela.


5. **Iniciar la Copia:**
* Presioná **"Iniciar / Reanudar"**.
* Revisá la lista de archivos y parámetros en la ventana de confirmación y hacé clic en **"Iniciar copia"**.
* Si existen conflictos de nombres en el destino, elegí la acción correspondiente para cada uno o aplicala a todos.


6. **Finalización:**
* Al concluir, la app emitirá un mensaje de confirmación y creará el archivo `.csv` de auditoría directamente en la carpeta destino.



---

## 📁 Archivos Generados por el Sistema

* `session_state.json`: Guarda de forma temporal el estado de cada tarea, permitiendo reanudar transferencias pausadas o interrumpidas.
* `temp_report.csv`: Registro de progreso temporal durante la ejecución.
* `reporte_copia_YYYYMMDDHHMMSS.csv`: Informe final firmado que se deposita en la carpeta de destino al completar la transferencia.

---

## 💡 Manejo de Errores y Logs

El panel inferior de consola registra el estado de cada operación en tiempo real:

* **Texto normal:** Avance estándar de copias y validaciones OK.
* **Texto rojo:** Fallos de integridad (mismatch de hash), permisos denegados o lectura de archivos bloqueados.
* **Texto gris:** Archivos omitidos por el usuario durante la resolución de conflictos.
