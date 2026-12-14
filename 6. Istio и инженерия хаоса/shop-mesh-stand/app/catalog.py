"""catalog — каталог товаров.

  GET /products/<id>   карточка товара (id от 1 до 20) за 5–20 мс; неизвестный id — 404.
  GET /healthz         проверка готовности.

В ответе есть поле "version" — какая версия каталога (метка version пода) ответила.
"""
from common import VERSION, Handler, serve, work

PRODUCTS = {
    1: ("Кружка «Работает у меня»", 590),
    2: ("Футболка «kubectl apply»", 1490),
    3: ("Наклейка «Не трогай прод»", 150),
    4: ("Термос «Долгий деплой»", 1890),
    5: ("Блокнот «Постмортем»", 390),
    6: ("Худи «Сервисная сетка»", 3490),
    7: ("Коврик для мыши «404»", 490),
    8: ("Носки «Sidecar»", 450),
    9: ("Значок «Envoy»", 190),
    10: ("Ручка «Ретрай»", 120),
    11: ("Кепка «Таймаут»", 990),
    12: ("Рюкзак «Chaos Day»", 4590),
    13: ("Брелок «Circuit Breaker»", 290),
    14: ("Шопер «Kiali»", 690),
    15: ("Плед «Дежурный»", 2490),
    16: ("Стакан «p95»", 540),
    17: ("Магнит «SLO 99,9 %»", 160),
    18: ("Зонт «Отказоустойчивость»", 1290),
    19: ("Подушка «Кластер спит»", 1590),
    20: ("Набор стикеров «YAML»", 250),
}


class Catalog(Handler):
    def process(self, method, path):
        if method != "GET" or not path.startswith("/products/"):
            return
        work(5, 20)
        product_id = path[len("/products/"):]
        if not product_id.isdigit() or int(product_id) not in PRODUCTS:
            return self.reply(404, {"error": "product not found"})
        name, price = PRODUCTS[int(product_id)]
        self.reply(200, {"id": int(product_id), "name": name, "price_rub": price, "version": VERSION})


if __name__ == "__main__":
    serve(Catalog)
