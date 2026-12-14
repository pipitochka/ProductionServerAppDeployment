"""payments — платёжный сервис (имитация внешнего провайдера).

  POST /pay      тело {"order_id": ...}: оплата за 30–80 мс → 200 {"payment_id": ..., "status": "approved"}.
  GET  /healthz  проверка готовности.
"""
import uuid

from common import Handler, serve, work


class Payments(Handler):
    def process(self, method, path):
        if method != "POST" or path != "/pay":
            return
        payment = self.read_json() or {}
        work(30, 80)
        self.extra["order_id"] = payment.get("order_id")
        self.reply(200, {"payment_id": "pay-" + uuid.uuid4().hex[:8], "status": "approved"})


if __name__ == "__main__":
    serve(Payments)
