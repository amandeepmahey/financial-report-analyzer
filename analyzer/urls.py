from django.urls import path

from analyzer import views

app_name = "analyzer"

urlpatterns = [
    # Root -> Dashboard
    path("", views.dashboard_view, name="dashboard"),
    # Authentication
    path("register/", views.register_view, name="register"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    # Documents
    path("documents/", views.documents_view, name="documents"),
    path("documents/upload/", views.document_upload_view, name="document_upload"),
    path("documents/<int:pk>/", views.document_detail_view, name="document_detail"),
    path("documents/<int:pk>/delete/", views.document_delete_view, name="document_delete"),
    # Chat UI & API
    path("chat/", views.chat_view, name="chat"),
    path("chat/<int:session_id>/", views.chat_view, name="chat_session"),
    path("api/chat/send/", views.chat_send_message_view, name="chat_send"),
    path(
        "api/chat/sessions/<int:session_id>/rename/",
        views.chat_rename_session_view,
        name="chat_rename_session",
    ),
    path(
        "api/chat/sessions/<int:session_id>/delete/",
        views.chat_delete_session_view,
        name="chat_delete_session",
    ),
]
