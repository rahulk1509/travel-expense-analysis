from django.contrib import admin
from .models import Employee,Trip,Claim,PolicyLimit,Flag,Bill,CityTier

admin.site.register(Employee)
admin.site.register(Trip)
admin.site.register(Claim)
admin.site.register(PolicyLimit)
admin.site.register(CityTier)
admin.site.register(Flag)
admin.site.register(Bill)
# Register your models here.
