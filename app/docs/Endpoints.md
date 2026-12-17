# Rutas de la API

Salvo `POST /auth/token` y `POST /auth/logout`, todas las rutas requieren un JWT (cookie `vertex_access_token` o header `Authorization: Bearer`). Las respuestas de negocio usan `{"status":"ok","result":...}`.

Cada ruta debe estar registrada en la tabla `endpoints` por su template (por ejemplo `/entities/{entity_id}`); de lo contrario responde HTTP 403. Ver [PermissionMiddleware.md](PermissionMiddleware.md).

## Autenticación

- `POST /auth/token`: login por email o CUIT. Emite el JWT en una cookie `httpOnly`; responde `user_level` y `expires_in`.
- `POST /auth/logout`: borra la cookie de sesión. Pública.

## Usuarios internos

- `GET /users/all` — admin/super.
- `GET /users/me`
- `PUT /users/me`
- `PUT /users/me/changePassword`
- `POST /users/newUser` — admin/super.
- `DELETE /users/delete?user_id={id}` — admin/super.
- `PUT /users/changePermisson` — admin/super; se conserva el nombre histórico de la ruta.

## Clientes

- `GET /clients/all` — usuarios internos.
- `POST /clients/create` — admin/super.
- `PUT /clients/update?client_id={id}` — admin/super.
- `DELETE /clients/delete?client_id={id}` — admin/super.
- `GET /clients/me` — cliente autenticado.
- `PUT /clients/me/changePassword` — cliente autenticado.

## Entidades

- `GET /entities/all` — admin/super; un admin sólo ve su entidad.
- `GET /entities/{entity_id}` — admin/super y limitado por entidad.

No hay endpoint de alta, modificación ni baja de entidades. Esa administración se realiza directamente en la base de datos.

## Saldos y movimientos

- `GET /balance/all`
- `GET /balance/detail?account_id={id}`
- `POST /balance/create` — admin/super.
- `PUT /balance/update-fee`
- `DELETE /balance/delete`
- `POST /balance/withdraw-fee`
- `GET /balance/fee-withdrawals`
- `GET /balance/client/all` — sólo el cliente autenticado.
- `GET /balance/client/detail` — sólo una cuenta del cliente autenticado.

## Notas de crédito y débito

Ajustes internos del saldo (`balance_amount`) sin pago ni transacción. No son comprobantes fiscales. Las notas no se editan ni se borran: se anulan y la anulación revierte su efecto. Aparecen como movimientos `Nota de credito` / `Nota de debito` en `/balance/detail` y `/balance/client/detail`.

- `POST /adjustments/create` — sólo administradores. `type` es `credito` (suma) o `debito` (resta). Responde 409 si la moneda no coincide. Una nota de débito puede dejar el saldo negativo. Numeración correlativa por entidad y tipo (`NC-0001`, `ND-0001`).
- `POST /adjustments/annul` — sólo administradores; exige motivo. Responde 409 si ya está anulada o si anular una nota de crédito dejaría el saldo negativo.
- `GET /adjustments/all?balance_id=` — usuarios internos.
- `GET /adjustments/detail?id=` — usuarios internos.

## Transacciones y conciliación

- `POST /trx/reconcile-pending` — usuarios internos; inicia la conciliación de la entidad en segundo plano y responde 202 con el estado de la ejecución. Responde 409 si ya hay una en curso. Ver [Conciliacion.md](Conciliacion.md).
- `GET /trx/reconcile-pending` — usuarios internos; estado de la última conciliación de la entidad (`idle`, `running`, `completed` con `result`, `failed` con `error`).
- `POST /trx/{trx_id}/reconcile` — admin/super; concilia a mano un comprobante `pendiente` o `vencida` con los mismos efectos que el job. 404 si no es de la entidad, 409 si el estado no lo permite. Ver [Conciliacion.md](Conciliacion.md).
- `DELETE /trx/{trx_id}` — admin/super; borra físicamente un comprobante no conciliado (fila de `trx`, fila de `transaction_documents` y objeto en S3) y responde 200 con `{"id", "trx_id", "deleted", "storage_deleted"}`. 404 si no es de la entidad, 409 si está `conciliado`. Ver [Conciliacion.md](Conciliacion.md).
- `GET /trx/all`
- `GET /trx/report.csv` — reporte CSV para usuarios internos; admite `month`, `date_from`, `date_to` (sobre la fecha de recepción del cliente), `status`, `client_id` y múltiples `account_ids`.
- `GET /trx/all_by_client` — sólo el cliente autenticado.
- `POST /trx/new` — acepta `received_date` opcional; si se omite usa la fecha actual de Argentina.
- `POST /trx/multiple/new` — cada transacción acepta `received_date` opcional; si se omite usa la fecha actual de Argentina.
- `POST /trx/{trx_id}/document-url` — devuelve una URL temporal para consultar el comprobante, si sigue disponible.
- `GET /trx/get_movement`
- `POST /trx/get_movements`
- `GET /trx/get_owner_accounts`
- `GET /trx/get_all_movements`
- `GET /trx/get_accounts`

## Pagos y órdenes

- `POST /payments/create` — puede dejar el saldo negativo.
- `POST /payment-orders/create` — sólo clientes. El importe puede superar el saldo actual.
- `GET /payment-orders/all`
- `GET /payment-orders/detail`
- `POST /payment-orders/execute` — sólo usuarios internos. Puede dejar el saldo negativo; responde 409 si el importe supera el pendiente de la orden.

## Otros

- `GET /products/all`
- `GET /currency/all`
- `GET /logs/all` — admin/super y limitado a actores de su entidad.
- `GET /dashboard/summary` — usuarios internos.
- `POST /extractorV2/extract` — extrae los datos del comprobante con Gemini; responde 409 si el comprobante ya fue cargado.
- `POST /extractorV2/aws-extract` (alias temporal compatible; también usa Gemini)
- `POST /documents/upload-sessions` — prepara la carga directa y privada de comprobantes a S3.
- `GET /documents/upload-sessions/{session_id}` — consulta el estado de una sesión propia.
- `POST /documents/upload-sessions/{session_id}/refresh` — renueva formularios de carga vencidos.
- `GET /documents/expired-summary` — admin/super; informa comprobantes que ya pueden eliminarse.
- `POST /documents/delete-expired` — admin/super; eliminación manual de archivos vencidos.

Swagger en desarrollo es la fuente exacta de parámetros y esquemas: `/docs`.
