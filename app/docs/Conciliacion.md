# Extracción, duplicados y conciliación

Este documento describe el ciclo de vida de un comprobante, desde que se sube hasta que acredita el saldo del cliente.

## 1. Extracción con Gemini

`POST /extractorV2/extract` recibe el archivo (PDF o imagen) y llama a `app/services/extractor/service.py`:

1. Valida tipo y tamaño del archivo.
2. Envía el contenido a la API de Google Gemini (`GEMINI_MODEL`, por defecto `gemini-2.5-flash`) mediante `gemini_client.py`.
3. Normaliza los campos devueltos (`normalizer.py`, `parsers.py`, `aliases.py`) y les asigna un puntaje de confianza (`scoring.py`, `heuristics.py`).
4. Calcula la identidad del comprobante (ver punto 2).

La respuesta mantiene el esquema tipado `DocumentExtractResponse`, sin el sobre `{"status","result"}`. Los errores de Gemini (cuota, timeout, respuesta inválida) se traducen a códigos HTTP con `retry_after` cuando corresponde.

`POST /extractorV2/aws-extract` es un alias histórico; también usa Gemini.

## 2. Detección de comprobantes repetidos

`app/services/ReceiptIdentityService.py` calcula dos huellas por comprobante:

| Huella | Cómo se calcula | Detecta |
|---|---|---|
| `file_sha256` | SHA-256 del archivo | el mismo archivo subido dos veces |
| `receipt_fingerprint` | SHA-256 del número de operación, monto en centavos y fecha y hora | el mismo comprobante en otro archivo (captura, reenvío) |

Si el número de operación tiene menos de cuatro caracteres, no se calcula `receipt_fingerprint`.

Ambas huellas son únicas por entidad. Si alguna ya existe, la extracción y el alta responden **HTTP 409** con los datos del comprobante original.

## 3. Alta y almacenamiento en S3

1. `POST /documents/upload-sessions` crea una sesión y devuelve formularios firmados para subir cada archivo directamente al bucket (`DOCUMENT_BUCKET`) bajo una clave de staging.
2. El frontend sube los archivos sin pasar por la API.
3. `POST /trx/new` o `POST /trx/multiple/new` confirman la sesión: crean cada `trx` en estado `pendiente` y mueven el archivo a su clave definitiva (`transaction_documents.status = active`).
4. `POST /trx/{trx_id}/document-url` devuelve una URL temporal (`DOCUMENT_VIEW_TTL_SECONDS`) para ver el comprobante.

Diseño completo en `../implementation_plan.md`.

## 4. Conciliación contra Interbanking

`POST /trx/reconcile-pending` (usuarios internos) inicia `app/jobs/validate_trx.py` para la entidad del usuario como tarea en segundo plano (`app/services/ReconciliationRunService.py`) y responde **202** con `run_id` y `state: running`. El frontend consulta `GET /trx/reconcile-pending` cada 2 segundos hasta que el estado pasa a `completed` (con `result`) o `failed` (con `error.status_code` y `error.detail`). Antes la conciliación corría dentro del request: si tardaba más que el timeout del proxy o del navegador, el frontend recibía un error y mostraba que no se había conciliado nada aunque el job seguía y conciliaba. El estado vive en memoria del proceso de la API. También puede correrse para todas las entidades:

```bash
python -m app.jobs.validate_trx
```

Sólo puede haber una ejecución a la vez: la API usa un lock en memoria (responde 409 si está ocupado) y el job toma además un advisory lock de PostgreSQL.

### Pasos

1. **Vencimiento.** Las transacciones `pendiente` con fecha de comprobante de hace más de un mes calendario pasan a `vencida`.
2. **Cuentas.** Obtiene de Interbanking las cuentas de la entidad y asocia cada transacción a su cuenta receptora (`receptor_cbu`). Las que no tienen cuenta se omiten.
3. **Fecha de acreditación.** `BusinessCalendarService` calcula el siguiente día hábil (fines de semana, feriados de `api.argentinadatos.com` y `ARGENTINA_BANK_HOLIDAYS`). Se aceptan movimientos con la fecha del comprobante o con esa fecha hábil.
4. **Movimientos.** Agrupa las transacciones por cuenta y rango de fechas y pide los movimientos a Interbanking una vez por grupo. Si la respuesta llega al límite de resultados, el grupo queda pendiente para no conciliar con datos truncados.
5. **Matching.** Un movimiento es candidato si:
   - es un crédito (`debit_credit_type = "C"`);
   - tiene el mismo monto absoluto;
   - su fecha está entre las fechas válidas.

   Las transferencias Banelco traen el CUIT del remitente en `voucher_number` ("movimiento identificado"). El matching se hace en tres pasadas:
   1. Cada comprobante sólo puede tomar un movimiento identificado con su propio `emisor_cuit`. Si la transferencia se hizo después del corte, también se busca en el día hábil siguiente.
   2. Los que quedan compiten por monto y fecha por los movimientos sin CUIT (COELSA, cupones).
   3. Un comprobante **sin** `emisor_cuit` (por ejemplo los de BNA, que no imprimen el CUIT de origen) puede tomar un movimiento identificado sólo si es el **único** libre con ese monto en la fecha del comprobante o su fecha hábil, y su CUIT no lo declara ningún comprobante todavía pendiente. Si hay más de uno, queda `pendiente`. Esta pasada nunca marca `repetido`.
6. **Huella del movimiento.** Cada movimiento recibe un `document_fingerprint` (SHA-256 de banco, cuenta, números de comprobante y operación, fecha, monto, CUIT y CBU). Si hay varios movimientos idénticos sin identificador fuerte, se numeran como slots (`<huella>:2`, `<huella>:3`…).
7. **Resultado.**
   - Si el movimiento ya fue usado por otra transacción conciliada y no quedan slots libres → `repetido`.
   - Si está libre → `conciliado`: se guarda la huella, se registra `reconciled_at`, se calcula la comisión (`fee_percentage` de la cuenta) y se acredita en `customers_balance` el monto menos la comisión. El archivo en S3 queda marcado para borrarse dos meses después.
   - Si no hay coincidencia → sigue `pendiente` para la próxima ejecución.

El índice único `uq_trx_conciliated_document_fingerprint` garantiza a nivel de base que un movimiento bancario no se use dos veces.

El `result` de una ejecución terminada resume la ejecución con `checked`, `conciliated`, `repeated`, `expired`, `skipped`, `skipped_by_reason`, `still_pending`, `movement_requests`, `movement_cache_hits` y `duration_seconds`.

## 5. Conciliación manual

`POST /trx/{trx_id}/reconcile` (usuarios `admin` o `super`; `trx_id` es el id interno) concilia a mano un comprobante en estado `pendiente` o `vencida`. Se usa cuando el cliente verificó en el home banking que el dinero ingresó, pero el job no encontró el movimiento en Interbanking.

Llama a la misma función del job (`update_trx_status`), así que tiene exactamente los mismos efectos: estado `conciliado`, `reconciled_at`, comisión según `fee_percentage` de la cuenta, acreditación en `customers_balance` y `delete_after` del archivo a dos meses. No guarda `document_fingerprint` porque no hay movimiento bancario asociado. Nada en la API ni en la interfaz distingue una conciliación manual de una automática; sólo queda la línea `[MANUAL RECONCILIATION]` en el log de la aplicación y la request en la tabla `logs`.

Responde **404** si el comprobante no existe o es de otra entidad, y **409** si no está `pendiente` ni `vencida` (incluido un doble click) o si la cuenta del cliente está deshabilitada. No hay flujo para revertirla.

En el frontend aparece como botón **Conciliar manualmente** en el detalle de la transacción (vista de la empresa), sólo para administradores.

La ruta debe registrarse en `endpoints` (`migrations/20261202_manual_reconciliation.sql`).

## 6. Borrado de comprobantes no conciliados

`DELETE /trx/{trx_id}` (usuarios `admin` o `super`; `trx_id` es el id interno) borra físicamente un comprobante cargado por error, por ejemplo a un cliente equivocado. No hay soft delete.

- Sólo se permite si el comprobante **no** está `conciliado` (y no tiene `reconciled_at`): `pendiente`, `vencida` y `repetido` se pueden borrar porque nunca acreditaron saldo. Un conciliado responde **409**.
- En una sola transacción toma un lock de la fila de `trx`, borra su fila de `transaction_documents` y la de `trx`. Después del commit borra el objeto en S3; si S3 falla, la base ya quedó limpia y el log indica la clave para borrarla a mano.
- El lock serializa el borrado con el job: si el job concilia primero, el borrado responde 409; si el borrado gana, el `UPDATE` del job no afecta filas y no acredita nada.
- Al borrar la fila se liberan `file_sha256` y `receipt_fingerprint`, así que el mismo comprobante puede volver a cargarse al cliente correcto.
- Queda registrado en la tabla `logs` (ruta, método y usuario) y en el log de la aplicación con la línea `[RECEIPT DELETED]`, que incluye los datos del comprobante borrado.

En el frontend aparece como botón **Eliminar comprobante** en el detalle de la transacción, sólo para administradores y sólo si no está conciliado.

La ruta debe registrarse en `endpoints` (`migrations/20261217_delete_receipt_endpoint.sql`, que copia el permiso de `/trx/{trx_id}/reconcile`).

## Estados de una transacción

```text
pendiente ──► conciliado ◄── (manual) ── vencida
    │
    ├──► repetido
    └──► vencida
```

`rechazado` está aceptado como filtro en `GET /trx/report.csv`, pero ningún proceso actual asigna ese estado.

## Retención de comprobantes

- `GET /documents/expired-summary` (admin/super) informa los archivos con `delete_after` vencido.
- `POST /documents/delete-expired` (admin/super) los elimina de S3 y marca `transaction_documents.status = deleted`.
- Las sesiones de carga abandonadas expiran tras `DOCUMENT_SESSION_TTL_HOURS`; los objetos de staging se limpian con la regla lifecycle del bucket.
