"""shop — витрина магазина: единственный сервис, к которому приходят пользователи (через ingress gateway).

  GET  /product/<id>   страница товара:
                         1) catalog GET /products/<id> — ОБЯЗАТЕЛЬНО: без карточки товара страницы нет,
                            при отказе каталога — 502 {"error": "catalog unavailable"};
                         2) recommendations GET /recommendations?product=<id> — НЕОБЯЗАТЕЛЬНО:
                            при любой ошибке страница всё равно 200, но "recommendations": []
                            и "degraded": true (страница «деградировала», но работает).
  POST /checkout       оформление заказа, тело {"product": <id>, "quantity": <n>}:
                         orders POST /orders — ОБЯЗАТЕЛЬНО: при отказе — 502 {"error": "orders unavailable"};
                         успех — 201 {"order_id": ..., "status": "paid"}.
  GET  /healthz        проверка готовности (мимо пула слотов).

Как настоящий сервер, под shop обрабатывает одновременно не больше WORKERS запросов
(пул рабочих слотов, см. common.py); остальные ждут в очереди. Таймаут клиента при вызовах
соседей — UPSTREAM_TIMEOUT (10 с): значение «по умолчанию», которое никто не настраивал.
"""
import os

from common import Handler, serve

CATALOG_URL = os.environ.get("CATALOG_URL", "http://catalog:8080")
RECOMMENDATIONS_URL = os.environ.get("RECOMMENDATIONS_URL", "http://recommendations:8080")
ORDERS_URL = os.environ.get("ORDERS_URL", "http://orders:8080")


class Shop(Handler):
    def process(self, method, path):
        if method == "GET" and path.startswith("/product/"):
            self.product_page(path[len("/product/"):])
        elif method == "POST" and path == "/checkout":
            self.checkout()
        elif method == "GET" and path == "/":
            self.reply(200, {"service": "shop", "routes": ["GET /product/<id>  (id 1..20)",
                                                           "POST /checkout  {\"product\": <id>, \"quantity\": <n>}"]})

    def product_page(self, product_id):
        if not product_id.isdigit():
            return self.reply(404, {"error": "product not found"})
        status, product = self.call("catalog", "GET", f"{CATALOG_URL}/products/{product_id}")
        if status == 404:
            return self.reply(404, {"error": "product not found"})
        if status != 200 or not isinstance(product, dict):
            return self.reply(502, {"error": "catalog unavailable"})

        status, recs = self.call("recommendations", "GET",
                                 f"{RECOMMENDATIONS_URL}/recommendations?product={product_id}")
        degraded = status != 200 or not isinstance(recs, dict)
        self.extra["degraded"] = degraded
        self.reply(200, {"product": product,
                         "recommendations": [] if degraded else recs.get("recommendations", []),
                         "degraded": degraded})

    def checkout(self):
        body = self.read_json() or {}
        order = {"product": body.get("product", 1), "quantity": body.get("quantity", 1)}
        status, result = self.call("orders", "POST", f"{ORDERS_URL}/orders", body=order)
        if status != 201 or not isinstance(result, dict):
            return self.reply(502, {"error": "orders unavailable"})
        self.extra["order_id"] = result.get("order_id")
        self.reply(201, {"order_id": result.get("order_id"), "status": "paid"})


if __name__ == "__main__":
    serve(Shop)
