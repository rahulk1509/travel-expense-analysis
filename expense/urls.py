from django.urls import path
from . import views

urlpatterns = [
    path("claims/", views.claim_list, name="claim_list"),
]