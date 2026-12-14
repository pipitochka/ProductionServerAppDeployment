"""orders — сервис заказов.

  POST /orders   тело {"product": <id>, "quantity": <n>}: создаёт заказ и оплачивает его через
                 payments POST /pay. Оплата прошла — 201 {"order_id": ..., "status": "paid"};
                 любая ошибка оплаты (код не 200, таймаут, обрыв) — 502 {"error": "payment failed"}.
  GET  /healthz  проверка готовности.

Таймаут клиента при вызове payments — UPSTREAM_TIMEOUT (10 с).
"""
import os
import uuid

from common import Handler, serve

PAYMENTS_URL = os.environ.get("PAYMENTS_URL", "http://payments:8080")


class Orders(Handler):
    def process(self, method, path):
        if method != "POST" or path != "/orders":
            return
        order = self.read_json() or {}
        order_id = "ord-" + uuid.uuid4().hex[:8]
        self.extra["order_id"] = order_id
        status, _ = self.call("payments", "POST", f"{PAYMENTS_URL}/pay",
                              body={"order_id": order_id, "product": order.get("product"),
                                    "quantity": order.get("quantity")})
        if status != 200:
            return self.reply(502, {"error": "payment failed", "order_id": order_id})
        self.reply(201, {"order_id": order_id, "status": "paid"})


if __name__ == "__main__":
    serve(Orders)
