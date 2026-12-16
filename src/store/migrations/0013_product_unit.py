from django.db import migrations, models
from django.db.models.functions import Round


def classify_produce(apps, schema_editor):
    products = apps.get_model('store', 'Product').objects.using(schema_editor.connection.alias)
    for code, name in [('4870000000289', 'Apples Aport 1kg'), ('4870000000296', 'Potatoes 1kg'),
                       ('4870000000302', 'Tomatoes 1kg')]:
        products.filter(barcode=code, name=name).update(unit='kg')


class Migration(migrations.Migration):
    dependencies = [('store', '0012_stock_locations')]
    operations = [
        migrations.AddField(
            model_name='product', name='unit',
            field=models.CharField(choices=[('pcs', 'Pieces (pcs)'), ('kg', 'Kilograms (kg)'), ('L', 'Litres (L)')],
                                   default='pcs', max_length=3, verbose_name='Unit of measure'),
        ),
        migrations.RunPython(classify_produce, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(
                check=(models.Q(unit__in=('kg', 'L')) |
                       models.Q(unit='pcs', quantity=Round('quantity'), min_quantity=Round('min_quantity'))),
                name='product_unit_quantities',
            ),
        ),
    ]
