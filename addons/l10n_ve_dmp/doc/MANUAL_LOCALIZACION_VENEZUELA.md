# Manual Completo de Configuración, Operación y Publicación — Localización Venezuela (`l10n_ve_dmp`)

**Versión de Odoo:** 20.0 (Community & Enterprise)  
**Nombre técnico del módulo:** `l10n_ve_dmp`  
**Autores:** Andres D. · Eduardo P. · Francisco M.  
**Licencia:** `OPL-1` (Odoo Proprietary License v1.0)

---

## 1. Descripción General y Alcance Normativo

El módulo **`l10n_ve_dmp`** provee la localización fiscal y contable completa para empresas que operan en Venezuela bajo los lineamientos vigentes del **SENIAT**, integrándose de forma nativa con la contabilidad de Odoo 20 sin interferir con compañías de otros países dentro de la misma base de datos.

### Normativas cubiertas
- **Providencia Administrativa SNAT/2025/000054:** Retenciones de IVA (75% y 100%), formato legal de comprobante (`AAAAMM + 8 dígitos`), entrega al proveedor, conciliación contable y archivo **TXT quincenal** de 16 columnas.
- **Decreto 1.808 (Reglamento Parcial de la Ley de ISLR en Materia de Retenciones):** Catálogo de conceptos ISLR, tarifas por condición jurídica y residencia fiscal (`PNRE`, `PNNR`, `PJDO`, `PJND`), mínimos en Unidad Tributaria (UT), sustraendos, cálculo progresivo acumulado de **Tarifa N° 2** para `PJND`, retenciones de sueldos de empleados (concepto `001`) y archivo **XML mensual** del SENIAT.
- **Impuesto sobre Actividades Económicas (Retención Municipal):** Conceptos municipales por compañía/ordenanza, base configurable (monto sin impuesto o total) y comprobantes municipales.
- **Libros Fiscales Oficiales:** Libro de Compras y Libro de Ventas en **PDF** y **Excel (`.xlsx`)**, con desglose de alícuotas (16% general, 8% reducida, 31% adicional, exento, SDCF), importaciones, exportaciones, notas de crédito/débito y detalle opcional por sucursal.
- **Declaración de IVA:** Cuadrículas fiscales (`account.account.tag`) enlazadas automáticamente al Reporte de Declaración de IVA de Odoo.

---

## 2. Instalación y Requisitos Previos

### 2.1 Dependencias
El módulo instala o requiere los siguientes módulos estándar de Odoo 20:
- `l10n_ve` (Plan de cuentas base Venezuela)
- `base_address_extended`, `contacts`
- `account`, `account_debit_note`
- `sale`, `purchase`, `stock`, `product`, `mail`, `portal`

### 2.2 Qué hace el instalador automáticamente (`post_init_hook`)
Al instalar **`l10n_ve_dmp`**, el gancho `post_init_hook` realiza las siguientes tareas de forma segura y automática:
1. **Moneda oficial VES:** Activa el Bolívar Digital (`base.VES`) y lo asigna como moneda de Venezuela (`base.ve`), migrando compañías venezolanas que aún tengan `VEF` si no poseen asientos publicados.
2. **Plan de cuentas y diario de retenciones:** Crea las cuentas contables de retenciones (IVA, ISLR, Municipal — ventas como *activo circulante* y compras como *pasivo circulante*) y el diario **Retenciones VE**, asignándolos automáticamente a la compañía.
3. **Impuestos y Grupos Fiscales:** Alinea las alícuotas vigentes (16% general, 8% reducida, 31% adicional, Exento, SDCF) y clasifica los grupos de impuestos para los libros fiscales y las cuadrículas de la declaración de IVA.
4. **Identificadores de contactos existentes:** Normaliza RIFs eliminando guiones/espacios y mueve cédulas de identidad sin dígito verificador al identificador adicional `VE_CI`.
5. **Datos maestros precargados:**
   - Estados, Municipios y Parroquias de Venezuela.
   - Conceptos ISLR, tarifas por condición fiscal y tramos de Tarifa N° 2.
   - Histórico de Unidad Tributaria (UT).
   - Plantillas de correo para envío de comprobantes y recordatorios quincenales.

### 2.3 Aislamiento Multi-Compañía
La localización **solo se activa** en compañías cuyo **Paquete de Localización Fiscal** es **Venezuela (`ve`)** (o sucursales de una casa matriz venezolana). Las compañías de otros países en la misma base de datos no ven campos ni validaciones venezolanas.

---

## 3. Configuración Paso a Paso

### Paso 1: Verificar el Paquete Fiscal de la Compañía
1. Ir a **Contabilidad → Configuración → Ajustes**.
2. En la sección **Localización Fiscal**, confirmar que el paquete seleccionado sea **Venezuela**.
3. En la sección **Retenciones de Venezuela**, hacer clic en **Ajustes de la compañía** (o ir a **Ajustes → Usuarios y compañías → Compañías** y abrir su empresa).

### Paso 2: Configurar la Pestaña «Localización Venezuela» en la Compañía
En el formulario de la compañía → pestaña **Localización Venezuela**:

| Sección | Campo | Descripción |
| :--- | :--- | :--- |
| **Agente de Retención** | Agente de retención de IVA | Marcar si la empresa es Sujeto Pasivo Especial (SPE) designado agente de retención de IVA. |
| | Agente de retención de ISLR | Activo por defecto para personas jurídicas obligadas a retener ISLR. |
| | Retención Municipal | Activar si la empresa practica retenciones municipales a proveedores. |
| | Aplicar sobre | Elegir *Monto sin impuesto* o *Monto total* (según ordenanza municipal). |
| **Comprobantes** | Moneda de las Retenciones | Moneda en que se emiten los comprobantes (por defecto VES). Las facturas en divisas se convierten a la tasa del día de la factura. |
| | Retención de IVA automática | Si se activa, crea el borrador del comprobante IVA automáticamente al publicar una factura de proveedor. |
| | Retención de ISLR automática | Si se activa, crea el borrador del comprobante ISLR automáticamente al publicar una factura de proveedor con concepto ISLR. |
| **Recordatorio** | Recordatorio | Envía correos automáticos a los responsables/contactos con comprobantes en borrador: *Primera Quincena* (día 15), *Segunda Quincena* (último día del mes) o *Ambas*. |
| **IVA / ISLR / Municipal** | Diarios y Cuentas | Diario y cuenta por defecto para retenciones de compras (pasivo circulante) y ventas (activo circulante). |
| **Representante Legal** | Nombre, Cédula y Firma | Aparecen impresos en todos los comprobantes oficiales PDF de retención. |

> **Sucursales:** Una sucursal hereda automáticamente el estatus de agente de retención, el RIF y el representante legal de su casa matriz. Si no configura diarios o cuentas propios, usa los de su compañía principal.

### Paso 3: Configurar Diarios de Ventas (Número de Control Automático)
1. Ir a **Contabilidad → Configuración → Diarios**.
2. Abrir el diario de tipo **Ventas**.
3. Activar **Número de control automático**.
4. Verificar la secuencia asignada y el **Próximo número de control** (formato `00-00000001`). Al publicar cada factura, nota de crédito o nota de débito de cliente, el sistema asignará automáticamente el correlativo.

### Paso 4: Configurar Contactos (Proveedores y Clientes)
En **Contactos**, al crear o editar un contacto venezolano:
1. **Identificación fiscal:**
   - **RIF** en el campo *NIF / RIF* (ej. `J-12345678-4` o `V-12345678-1`): se normaliza automáticamente a mayúsculas sin guiones (`J123456784`). El sistema valida unicidad y determina automáticamente si es empresa (`J`, `G`, `C`) o persona natural (`V`, `E`, `P`).
   - **Cédula de Identidad** (sin dígito verificador): si se escribe en el campo RIF, se traslada automáticamente al identificador adicional **`VE_CI`**; extranjeros sin documento venezolano pueden usar **Pasaporte**.
2. **Condición ISLR (`islr_person_type`):** Campo unificado y editable directamente en el formulario:
   - `PNRE` — Persona Natural Residente
   - `PNNR` — Persona Natural No Residente
   - `PJDO` — Persona Jurídica Domiciliada
   - `PJND` — Persona Jurídica No Domiciliada
   - *Nota:* El sistema propone `PJDO` para jurídicas y `PNRE` para naturales, mantiene la residencia al cambiar de tipo de RIF y valida que la condición coincida con el tipo de persona.
3. **Tipo de Contribuyente (`contribuyente_seniat`):** `SPE` (Especial), `CO` (Ordinario), `CF` (Formal), `OC` (Ocasional), `PNC` (No Contribuyente).
4. **Tipo de Contacto (`filter_partner`):** *Cliente*, *Proveedor* o *Contacto* (filtra el contacto en los menús de Ventas y Compras).
5. **Dirección Venezuela:** Estado (obligatorio en empresas), Municipio y Parroquia.
6. **Pestaña «Retenciones»** (independiente por compañía):
   - **Retención IVA:** Marcar *Agente de retención* (si es cliente que nos retiene) y definir **% Retención de IVA** (`75%` general o `100%` art. 5 Prov. SNAT/2025/000054; vacío en proveedores aplica 75%). Opcionalmente definir cuentas contables específicas del contacto.
   - **Retención ISLR:** Marcar *¿Agente de retención de ingresos?* y, para contactos `PJND`, indicar el **Inicio del ejercicio fiscal (ISLR)** para acumulación de Tarifa N° 2.
   - **Retención Municipal:** Marcar si es agente municipal, licencia municipal, conceptos municipales aplicables y porcentaje.

### Paso 5: Configurar Catálogos de Retenciones y Productos
En **Contabilidad → Configuración → Retenciones de Venezuela**:
1. **Unidad Tributaria (`account.wh.ut`):** Registrar el valor vigente de la UT y su fecha de vigencia (Gaceta Oficial).
2. **Conceptos y Tarifas ISLR:** Verificar o ajustar conceptos del Decreto 1.808, sus códigos SENIAT, % de base imponible, % de retención, mínimo en UT y sustraendo en UT.
3. **Tramos de Tarifas ISLR:** Verificar los tramos progresivos de la **Tarifa N° 2** (15%, 22% y 34%).
4. **Conceptos Municipales:** Crear los conceptos de retención municipal de la compañía con su alícuota y ordenanza.
5. **Productos:** En cada producto o servicio sujeto a ISLR, asignar el campo **Concepto ISLR** en la pestaña *Contabilidad* para que se rellene automáticamente en las líneas de facturas de proveedor.

### Paso 6: Verificar Clasificación de Impuestos y Grupos de Impuestos
En **Contabilidad → Configuración → Grupos de Impuestos**, confirmar que cada grupo venezolano tenga su **Clasificación Fiscal** correcta (`Alícuota General`, `Alícuota Reducida`, `Alícuota General + Adicional`, `Exento`, `Sin Derecho a Crédito Fiscal (SDCF)` o `No es IVA`). Al cambiar la clasificación de un grupo, las cuadrículas de la declaración de IVA se actualizan automáticamente en todos sus impuestos.

---

## 4. Operación Diaria

### 4.1 Facturas de Proveedor y Retenciones a Proveedores
1. Crear la factura de proveedor en **Contabilidad → Proveedores → Facturas**.
2. Ingresar el **Número de factura del proveedor** (*Referencia*) y el **Número de Control** (ej. `00-00148520`). Si es importación, marcar *Factura de importación* y completar Planilla, Expediente y Fecha.
3. En las líneas, verificar los impuestos IVA y el **Concepto ISLR** (se hereda del producto o puede elegirse manualmente).
4. **Estimación en vivo:** Antes incluso de emitir comprobantes, el pie de la factura muestra las **Retenciones Estimadas** y el **Neto a Pagar**.
5. Publicar la factura:
   - Si las retenciones automáticas están activas, el borrador se crea solo.
   - De forma manual, ir a la pestaña **Retenciones** de la factura y pulsar **Generar Retención IVA**, **Generar Retención ISLR** o **Generar Retención Municipal** (también puede seleccionarse un lote de facturas desde la lista y usar el botón superior **Retenciones**).
6. Abrir el comprobante (o desde **Proveedores → Retenciones**), revisar fechas y líneas, y pulsar **Emitir**:
   - Se asigna el número legal consecutivo (`AAAAMM00000001`).
   - Se genera y publica el asiento contable de retención, conciliándose automáticamente contra la cuenta por pagar de la factura.
   - Puede emitir varios borradores a la vez desde la lista mediante *Acción → Emitir*.
7. Pulsar **Imprimir** para descargar el comprobante oficial en PDF o **Enviar por Correo** para remitirlo al proveedor (actualiza la *Fecha de entrega*).

> **Tarifa N° 2 (PJND):** Para proveedores no domiciliados con Tarifa N° 2, el botón **Recalcular Tarifa N° 2** en el comprobante borrador recalcula el tramo progresivo acumulado en el ejercicio fiscal del beneficiario descontando lo ya retenido.

### 4.2 Facturas de Cliente y Retenciones Sufridas (Clientes Agentes)
1. Publicar la factura de cliente (el **Número de Control** se asigna automáticamente si está activo en el diario).
2. Cuando el cliente agente de retención envía su comprobante:
   - Abrir la factura → pestaña **Retenciones** → **Generar Retención IVA / ISLR / Municipal** (o usar **Clientes → Retenciones → Facturas por Registrar**).
   - Ingresar el **Número de Comprobante del Cliente** (`code`), la **Fecha del Comprobante del Cliente** y la **Fecha de Recepción** (el Libro de Ventas usa la fecha de recepción para el período fiscal).
   - Pulsar **Emitir**: se contabiliza el activo por retención sufrida y se concilia contra la factura reduciendo el saldo pendiente del cliente.

### 4.3 Retenciones ISLR de Empleados (Concepto 001)
1. Ir a **Contabilidad → Proveedores → Retenciones → Retenciones ISLR de Empleados**.
2. Registrar manualmente o importar vía Excel/CSV una línea por empleado y pago (Fecha, Nombre, RIF, Monto pagado, Porcentaje y Monto retenido).
3. Estas líneas se incluyen automáticamente en el **XML mensual de ISLR** bajo el código `001`.

### 4.4 Notas de Crédito y Débito Fiscales
- Utilizar los asistentes de **Nota de Crédito** y **Nota de Débito** directamente desde la factura original para preservar el vínculo con la *Factura Afectada*, que se reporta automáticamente en los Libros Fiscales y en el archivo TXT de IVA.

### 4.5 Libros Fiscales (Compras y Ventas)
1. Ir a **Contabilidad → Informes → Impuestos → Libros Fiscales**.
2. Crear un nuevo libro eligiendo:
   - **Libro:** *Libro de Compras* o *Libro de Ventas*
   - **Período:** *Desde* y *Hasta*
   - **Detalle por Sucursal** (si la compañía tiene sucursales): genera primero el libro consolidado y luego una sección individual por sucursal.
3. Pulsar **Actualizar Libro** para cargar todas las facturas, notas y comprobantes del período.
4. Revisar las pestañas **Facturas Fiscales**, **Retenciones** y **Resumen**.
5. Enviar a aprobación (**Enviar a Aprobar** → **Aprobar**) y exportar con **Imprimir PDF** o **Exportar Excel**.

### 4.6 Archivos Oficiales SENIAT (TXT IVA y XML ISLR)
1. Ir a **Contabilidad → Informes → Impuestos → Archivos SENIAT (TXT / XML)**.
2. Seleccionar el tipo de archivo:
   - **Retenciones de IVA (TXT, quincenal):** elegir Año, Mes y Quincena (1ra: días 1-15; 2da: día 16 al fin de mes). Genera el archivo `.txt` de 16 columnas separadas por tabulador listo para subir al portal SENIAT.
   - **Retenciones de ISLR (XML, mensual):** elegir Año y Mes. Incluye todas las retenciones ISLR emitidas a proveedores + las retenciones ISLR de empleados (código 001). Genera el archivo `.xml` listo para el portal SENIAT.
3. Pulsar **Generar Archivo** para descargarlo inmediatamente.

---

## 5. Cómo Publicar el Módulo en Odoo Apps Store

### 5.1 Archivos ya preparados en `l10n_ve_dmp`
El módulo ya cuenta con toda la estructura exigida por Odoo Apps Store:
- **`__manifest__.py`**: contiene `name`, `version` (`20.0.1.0.0`), `category` (`Accounting/Localizations`), `summary`, `description`, `author`, `license` (`OPL-1`), `price` (`450.00`), `currency` (`USD`), `images` (`['static/description/banner.png']`), `countries` (`['ve']`) y `application` (`True`).
- **`static/description/icon.png`**: ícono oficial de la app en Odoo y en la tienda.
- **`static/description/banner.png`**: portada principal (`1200×600`, proporción 2:1) que se muestra en los resultados de búsqueda del Store.
- **`static/description/workflow_overview.png`**: diagrama visual incrustado en la ficha del producto.
- **`static/description/index.html`**: página de presentación HTML responsive (Bootstrap sin scripts externos ni CSS externos) que Odoo Apps Store renderiza como descripción oficial del módulo.
- **`doc/MANUAL_LOCALIZACION_VENEZUELA.md`** y **`README.md`**: documentación completa para el comprador.

> **Sugerencia opcional de capturas reales:** La base de datos limpia `ve20_dmp_test` ya fue poblada con datos demostrativos en español (empresa *Distribuidora Andina DMP, C.A.*, contactos PJDO/PNRE/SPE, facturas, comprobantes IVA/ISLR y libros fiscales). Si desea añadir capturas de pantalla reales de la interfaz dentro de `static/description/` (ej. `screen_partner.png`, `screen_retention.png`, `screen_book.png`), simplemente guárdelas en esa carpeta y agréguelas como `<img src="screen_...png"/>` en `static/description/index.html`.

### 5.2 Proceso paso a paso para subirlo a Odoo Apps Store

1. **Crear un repositorio Git (GitHub, GitLab o Bitbucket):**
   - Odoo Apps Store **no** sube archivos `.zip` manualmente; escanea automáticamente un repositorio Git.
   - Crear un repositorio (público o privado; si el módulo es pago como `l10n_ve_dmp`, **debe ser privado** para proteger el código fuente).
   - Crear la rama con el nombre exacto de la versión de Odoo: **`20.0`**.
   - Colocar la carpeta **`l10n_ve_dmp/`** directamente en la raíz del repositorio (o dentro de una subcarpeta estándar). Asegurarse de **NO subir** carpetas `__pycache__/`, archivos `.pyc` ni datos temporales (añadir un `.gitignore`).

2. **Registrar el repositorio en Odoo Apps Store:**
   - Iniciar sesión en [https://apps.odoo.com](https://apps.odoo.com) con su cuenta de vendedor/partner de Odoo.
   - Ir al perfil de usuario → **My Apps / Vendor Dashboard** → **Repositories** → **Add Repository** (o **Register a repository**).
   - Pegar la URL del repositorio Git (formato SSH recomendado si es privado, ej. `git@github.com:usuario/odoo-l10n-ve-dmp.git`) e indicar la rama **`20.0`**.
   - Si el repositorio es privado, Odoo le entregará una **SSH Deploy Key** (clave pública): copiarla y agregarla en GitHub/GitLab bajo *Settings → Deploy Keys* (con permiso solo de lectura).

3. **Configurar datos de vendedor y pagos (módulos pagos):**
   - En el **Vendor Dashboard** de Odoo Apps Store, completar los datos fiscales/bancarios de cobro (cuenta bancaria/IBAN o PayPal/Stripe según disponibilidad) y aceptar los términos del *Odoo Apps Store Vendor Agreement*.
   - Recordar la comisión estándar de Odoo Apps Store: **70% para el autor / 30% para Odoo**.
   - Verificar que el campo `license` en `__manifest__.py` sea **`OPL-1`** (obligatorio para módulos pagos propietarios en el Store; ya está configurado así).

4. **Validación automática (Scan) y Publicación:**
   - Pulsar **Scan** en el panel de repositorios de Odoo Apps Store.
   - Odoo descargará la rama `20.0`, validará el `__manifest__.py`, el archivo `static/description/index.html`, la imagen de portada (`images`), la licencia y el precio.
   - Si hay alguna advertencia (por ejemplo, etiquetas HTML no permitidas o falta de URL de soporte), el panel mostrará el detalle exacto.
   - Una vez aprobado el escaneo (en apps pagas nuevas, el equipo de Odoo suele hacer una breve revisión manual inicial de 1 a 3 días hábiles), el módulo quedará **publicado y disponible para compra** en `https://apps.odoo.com/apps/modules/20.0/l10n_ve_dmp`.

5. **Actualizaciones futuras:**
   - Cada vez que haga `git push` a la rama `20.0` incrementando la versión en `__manifest__.py` (por ejemplo `20.0.1.0.1`), Odoo Apps Store detectará el cambio automáticamente (o mediante webhook/Scan) y los compradores podrán descargar la nueva versión.

---

## 6. Pruebas Automatizadas Incluidas

El módulo incluye una suite de pruebas en `tests/` con más de 110 casos de prueba que verifican:
- Configuración multi-compañía y sucursales (`test_company_settings.py`)
- Validación y normalización de RIF, Cédula `VE_CI` y Pasaporte (`test_partner_identification.py`)
- Campo unificado `islr_person_type` (`PNRE`, `PNNR`, `PJDO`, `PJND`) y retenciones ISLR/IVA (`test_partner_islr_person_type.py`)
- Cuentas de retención y aislamiento por compañía (`test_retention_accounts.py`, `test_partner_company.py`)
- Estimaciones de retenciones en facturas (`test_retention_estimate.py`)
- Números de control automáticos (`test_control_number.py`)
- Clasificación fiscal de grupos de impuestos y Declaración de IVA (`test_tax_group_type.py`, `test_iva_tax_report.py`)

Comando para ejecutar todas las pruebas:
```bash
odoo-bin -c odoo.conf -d <base_de_datos> --test-tags=l10n_ve_dmp --stop-after-init
```
