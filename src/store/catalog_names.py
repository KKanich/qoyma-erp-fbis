"""Russian and Kazakh names for the demo catalog.

Product.name / Category.name stay the base (English) name; name_ru / name_kk are shown
when the interface is in that language. Used by migration 0009 and by seed_demo.
"""

CATEGORY_NAMES = {
    'Bakery': ('Выпечка', 'Нан өнімдері'),
    'Dairy': ('Молочные продукты', 'Сүт өнімдері'),
    'Drinks': ('Напитки', 'Сусындар'),
    'Fruits & Vegetables': ('Фрукты и овощи', 'Жемістер мен көкөністер'),
    'Grocery': ('Бакалея', 'Азық-түлік'),
    'Meat': ('Мясо', 'Ет'),
    'Sweets': ('Сладости', 'Тәттілер'),
    'Ұлттық өнімдер': ('Национальные продукты', 'Ұлттық өнімдер'),
    'Pantry staples': ('Бакалея', 'Бакалея'),
    'Canned foods': ('Консервы', 'Консервілер'),
    'Dried fruit': ('Сухофрукты', 'Кептірілген жемістер'),
    'Breakfast': ('Сухие завтраки', 'Құрғақ таңғы ас'),
    'Condiments': ('Соусы и приправы', 'Тұздықтар мен дәмдеуіштер'),
    'Baking': ('Для выпечки', 'Нан пісіруге арналған өнімдер'),
    'Tea and coffee': ('Чай и кофе', 'Шай мен кофе'),
    'Juices': ('Соки', 'Шырындар'),
    'Snacks': ('Снеки', 'Тіскебасарлар'),
    'Grains': ('Крупы', 'Жармалар'),
    'Legumes': ('Бобовые', 'Бұршақ дақылдары'),
    'Spices': ('Специи', 'Дәмдеуіштер'),
}

PRODUCT_NAMES = {
    'Apple Juice 1L': ('Яблочный сок 1 л', 'Алма шырыны 1 л'),
    'Apples Aport 1kg': ('Яблоки Апорт 1 кг', 'Апорт алмасы 1 кг'),
    'Ayran 0.5L': ('Айран 0,5 л', 'Айран 0,5 л'),
    'Black Tea 100 bags': ('Чёрный чай 100 пак.', 'Қара шай 100 пакет'),
    'Buckwheat 900g': ('Гречка 900 г', 'Қарақұмық 900 г'),
    'Butter 72.5% 180g': ('Сливочное масло 72,5% 180 г', 'Сары май 72,5% 180 г'),
    'Chicken Fillet 1kg': ('Куриное филе 1 кг', 'Тауық филесі 1 кг'),
    'Chocolate Kazakhstan 100g': ('Шоколад «Казахстан» 100 г', '«Қазақстан» шоколады 100 г'),
    'Coca-Cola 1L': ('Coca-Cola 1 л', 'Coca-Cola 1 л'),
    'Cottage Cheese 5% 200g': ('Творог 5% 200 г', 'Сүзбе 5% 200 г'),
    'Croissant': ('Круассан', 'Круассан'),
    'Flour 2kg': ('Мука 2 кг', 'Ұн 2 кг'),
    'Fresh Beef 1kg': ('Говядина свежая 1 кг', 'Жас сиыр еті 1 кг'),
    'Horse Meat Kazy 500g': ('Казы из конины 500 г', 'Жылқы қазысы 500 г'),
    'Kefir 1L': ('Кефир 1 л', 'Кефир 1 л'),
    'Lepyoshka': ('Лепёшка', 'Таба нан'),
    'Milk 2.5% 1L': ('Молоко 2,5% 1 л', 'Сүт 2,5% 1 л'),
    'Minced Beef 500g': ('Фарш говяжий 500 г', 'Сиыр тартпа еті 500 г'),
    'Mineral Water Sary-Agash 1L': ('Минеральная вода «Сарыагаш» 1 л', '«Сарыағаш» минералды суы 1 л'),
    'Pasta Spaghetti 400g': ('Спагетти 400 г', 'Спагетти 400 г'),
    'Potatoes 1kg': ('Картофель 1 кг', 'Картоп 1 кг'),
    'Rakhat Candies 250g': ('Конфеты «Рахат» 250 г', '«Рахат» кәмпиттері 250 г'),
    'Rice 1kg': ('Рис 1 кг', 'Күріш 1 кг'),
    'Rye Bread': ('Ржаной хлеб', 'Қара нан'),
    'Sour Cream 20% 400g': ('Сметана 20% 400 г', 'Қаймақ 20% 400 г'),
    'Sugar 1kg': ('Сахар 1 кг', 'Қант 1 кг'),
    'Sunflower Oil 1L': ('Подсолнечное масло 1 л', 'Күнбағыс майы 1 л'),
    'Tomatoes 1kg': ('Помидоры 1 кг', 'Қызанақ 1 кг'),
    'Water 1.5L': ('Вода 1,5 л', 'Су 1,5 л'),
    'White Bread Baton': ('Батон белый', 'Ақ батон'),
    'Шұбат 1л': ('Шубат 1 л', 'Шұбат 1 л'),
    'Қымыз 1л': ('Кумыс 1 л', 'Қымыз 1 л'),
    'Құрт 200г': ('Курт 200 г', 'Құрт 200 г'),
    'Pearl barley 800g': ('Перловая крупа 800 г', 'Арпа жармасы 800 г'),
    'Chickpeas 400g': ('Нут 400 г', 'Ноқат 400 г'),
    'Dried apricots 150g': ('Курага 150 г', 'Кептірілген өрік 150 г'),
    'Rolled oats 500g': ('Овсяные хлопья 500 г', 'Сұлы үлпегі 500 г'),
    'Tomato paste 200g': ('Томатная паста 200 г', 'Томат пастасы 200 г'),
    'Baking powder 100g': ('Разрыхлитель 100 г', 'Қамыр қопсытқыш 100 г'),
    'Ground coffee 200g': ('Молотый кофе 200 г', 'Ұнтақталған кофе 200 г'),
    'Pear juice 1L': ('Грушевый сок 1 л', 'Алмұрт шырыны 1 л'),
    'Roasted seeds 100g': ('Жареные семечки 100 г', 'Қуырылған шемішке 100 г'),
    'Millet 800g': ('Пшено 800 г', 'Тары 800 г'),
    'Red lentils 500g': ('Красная чечевица 500 г', 'Қызыл жасымық 500 г'),
    'Ground paprika 50g': ('Молотая паприка 50 г', 'Ұнтақталған паприка 50 г'),
    'Couscous 500g': ('Кускус 500 г', 'Кускус 500 г'),
    'Sweetcorn 340g': ('Сладкая кукуруза 340 г', 'Тәтті жүгері 340 г'),
    'Corn flakes 300g': ('Кукурузные хлопья 300 г', 'Жүгері үлпегі 300 г'),
    'Apple vinegar 500ml': ('Яблочный уксус 500 мл', 'Алма сірке суы 500 мл'),
    'Salted crackers 200g': ('Солёные крекеры 200 г', 'Тұзды крекер 200 г'),
    'Cumin seeds 40g': ('Зира 40 г', 'Зире 40 г'),
}


def fill_names(Category, Product):
    """Set name_ru / name_kk where they are empty (safe to run many times)."""
    for model, names in ((Category, CATEGORY_NAMES), (Product, PRODUCT_NAMES)):
        for obj in model.objects.filter(name__in=list(names)):
            ru, kk = names[obj.name]
            changed = []
            if not obj.name_ru:
                obj.name_ru = ru
                changed.append('name_ru')
            if not obj.name_kk:
                obj.name_kk = kk
                changed.append('name_kk')
            if changed:
                model.objects.filter(pk=obj.pk).update(**{f: getattr(obj, f) for f in changed})


# Some earlier exam databases have no translated fields for the additional vendor catalog.
NAMES = {key: {'ru': ru, 'kk': kk} for key, (ru, kk) in {**PRODUCT_NAMES, **CATEGORY_NAMES}.items()}


def catalog_name(name, language):
    return NAMES.get(name, {}).get(language, name)
