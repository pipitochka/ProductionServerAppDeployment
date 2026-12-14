"""Контроллер семинара: шарик, звезда, гирлянда, ёлка.

Цикл раз в 5 секунд сравнивает желаемое с тем, что уже лежит в API, и делает один шаг:
  * Ball и Star без status.ready получают status.ready=true;
  * Garland держит ровно spec.count шариков своего размера и цветов;
  * Tree вешает spec.garlands гирлянд и, если spec.star, одну звезду.

Длину гирлянды контроллер не проверяет сам: CRD не примет count * spacing > 10.
Ёлку без гирлянд и без звезды тоже не примет API. Здесь только приведение к spec.
Повтор прохода безопасен: существующие объекты не пересоздаются.
"""
import os
import time

from kubernetes import client, config

GROUP = "newyear.example.com"
VERSION = "v1"
NAMESPACE = os.environ.get("NAMESPACE", "newyear")
INTERVAL = int(os.environ.get("INTERVAL", "5"))
# 0.25 м укладывается в двоичную дробь, 40 шагов — ровно 10 м.
SPACING_M = 0.25

api = None


def log(message):
    print(message, flush=True)


def list_named(plural):
    result = api.list_namespaced_custom_object(GROUP, VERSION, NAMESPACE, plural)
    return {item["metadata"]["name"]: item for item in result.get("items", [])}


def owner_ref(parent):
    return {
        "apiVersion": f"{GROUP}/{VERSION}",
        "kind": parent["kind"],
        "name": parent["metadata"]["name"],
        "uid": parent["metadata"]["uid"],
        "controller": True,
        "blockOwnerDeletion": True,
    }


def owned_by(obj, uid):
    for ref in obj["metadata"].get("ownerReferences") or []:
        if ref.get("uid") == uid:
            return True
    return False


def spec_matches(current, desired):
    current = current or {}
    return all(current.get(key) == value for key, value in desired.items())


def ensure(plural, name, spec, owner, existing):
    """Создаёт объект или приводит spec к желаемому. Чужой объект с тем же именем не трогает."""
    body_meta = {"name": name, "namespace": NAMESPACE, "ownerReferences": [owner]}
    current = existing.get(name)
    if current is None:
        api.create_namespaced_custom_object(
            GROUP, VERSION, NAMESPACE, plural,
            {"apiVersion": f"{GROUP}/{VERSION}", "kind": kind_of(plural),
             "metadata": body_meta, "spec": spec},
        )
        log(f"создал {plural}/{name}")
        return "created"
    if not owned_by(current, owner["uid"]):
        log(f"пропускаю {plural}/{name}: имя занято другим владельцем")
        return "foreign"
    if not spec_matches(current.get("spec"), spec):
        api.patch_namespaced_custom_object(
            GROUP, VERSION, NAMESPACE, plural, name, {"spec": spec},
        )
        log(f"обновил {plural}/{name}")
        return "updated"
    return "ok"


def delete(plural, name):
    api.delete_namespaced_custom_object(GROUP, VERSION, NAMESPACE, plural, name)
    log(f"удалил {plural}/{name}")


def kind_of(plural):
    return {"balls": "Ball", "stars": "Star", "garlands": "Garland", "trees": "Tree"}[plural]


def set_status(plural, obj, status):
    current = obj.get("status") or {}
    if all(current.get(key) == value for key, value in status.items()):
        return
    api.patch_namespaced_custom_object_status(
        GROUP, VERSION, NAMESPACE, plural, obj["metadata"]["name"], {"status": status},
    )
    log(f"status {plural}/{obj['metadata']['name']} {status}")


def garland_from_tree(tree):
    """Гирлянда на эту ёлку: две высоты, но не длиннее 10 м."""
    height = float(tree["spec"]["height"])
    size = int(tree["spec"]["garlandSize"])
    length = min(10.0, max(SPACING_M, 2 * height))
    count = max(1, min(40, int(length / SPACING_M)))
    colors = ["red", "blue", "green", "silver"]
    if size >= 20:
        colors = ["red", "gold", "blue", "green", "silver"]
    return {"count": count, "size": size, "colors": colors, "spacing": SPACING_M}


def reconcile_tree(tree, garlands, stars):
    uid = tree["metadata"]["uid"]
    name = tree["metadata"]["name"]
    owner = owner_ref(tree)
    wanted_garlands = {}
    if int(tree["spec"]["garlands"]) > 0:
        spec = garland_from_tree(tree)
        for index in range(1, int(tree["spec"]["garlands"]) + 1):
            wanted_garlands[f"{name}-garland-{index}"] = spec
    for garland_name, spec in wanted_garlands.items():
        ensure("garlands", garland_name, spec, owner, garlands)
    for garland_name, garland in garlands.items():
        if owned_by(garland, uid) and garland_name not in wanted_garlands:
            delete("garlands", garland_name)

    star_name = f"{name}-star"
    if tree["spec"]["star"]:
        size = min(100, max(1, int(round(float(tree["spec"]["height"]) * 10))))
        ensure("stars", star_name, {"size": size, "glow": True}, owner, stars)
    elif star_name in stars and owned_by(stars[star_name], uid):
        delete("stars", star_name)


def reconcile_garland(garland, balls):
    uid = garland["metadata"]["uid"]
    name = garland["metadata"]["name"]
    spec = garland["spec"]
    colors = spec["colors"]
    owner = owner_ref(garland)
    wanted = {}
    for index in range(1, int(spec["count"]) + 1):
        wanted[f"{name}-{index}"] = {
            "size": int(spec["size"]),
            "color": colors[(index - 1) % len(colors)],
        }
    for ball_name, ball_spec in wanted.items():
        ensure("balls", ball_name, ball_spec, owner, balls)
    for ball_name, ball in balls.items():
        if owned_by(ball, uid) and ball_name not in wanted:
            delete("balls", ball_name)


def mark_ready():
    balls = list_named("balls")
    stars = list_named("stars")
    garlands = list_named("garlands")
    trees = list_named("trees")
    for ball in balls.values():
        set_status("balls", ball, {"ready": True})
    for star in stars.values():
        set_status("stars", star, {"ready": True})
    for garland in garlands.values():
        owned = [ball for ball in balls.values() if owned_by(ball, garland["metadata"]["uid"])]
        length = round(float(garland["spec"]["count"]) * float(garland["spec"]["spacing"]), 2)
        ready = len(owned) == int(garland["spec"]["count"])
        set_status("garlands", garland, {"ready": ready, "balls": len(owned), "lengthM": length})
    for tree in trees.values():
        uid = tree["metadata"]["uid"]
        owned_garlands = [item for item in garlands.values() if owned_by(item, uid)]
        star = next((item for item in stars.values() if owned_by(item, uid)), None)
        want_star = bool(tree["spec"]["star"])
        balls_total = 0
        length = None
        garlands_ready = len(owned_garlands) == int(tree["spec"]["garlands"]) and int(tree["spec"]["garlands"]) >= 0
        for garland in owned_garlands:
            balls_total += len([ball for ball in balls.values() if owned_by(ball, garland["metadata"]["uid"])])
            length = round(float(garland["spec"]["count"]) * float(garland["spec"]["spacing"]), 2)
            if len([ball for ball in balls.values() if owned_by(ball, garland["metadata"]["uid"])]) != int(garland["spec"]["count"]):
                garlands_ready = False
        star_ready = (star is not None) if want_star else star is None
        status = {
            "ready": garlands_ready and star_ready and balls_total == expected_balls(tree),
            "garlands": len(owned_garlands),
            "star": star is not None,
            "balls": balls_total,
        }
        if length is not None:
            status["garlandLengthM"] = length
        set_status("trees", tree, status)


def expected_balls(tree):
    if int(tree["spec"]["garlands"]) == 0:
        return 0
    return int(tree["spec"]["garlands"]) * garland_from_tree(tree)["count"]


def reconcile():
    trees = list_named("trees")
    garlands = list_named("garlands")
    stars = list_named("stars")
    balls = list_named("balls")
    for tree in trees.values():
        reconcile_tree(tree, garlands, stars)
    garlands = list_named("garlands")
    for garland in garlands.values():
        reconcile_garland(garland, balls)
    mark_ready()


def main():
    global api
    config.load_incluster_config()
    api = client.CustomObjectsApi()
    log(f"контроллер namespace={NAMESPACE} интервал={INTERVAL}s")
    while True:
        try:
            reconcile()
        except client.ApiException as error:
            log(f"ошибка API {error.status}: {error.reason}")
        except Exception as error:
            log(f"ошибка {type(error).__name__}: {error}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
