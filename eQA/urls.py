"""
URL configuration for eQA project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path

from account.page_views import AuthPageView
from project.page_views import ProjectWorkspaceView
from understanding.views import version_understanding

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', AuthPageView.as_view(), name='home'),
    path('projects/', ProjectWorkspaceView.as_view(), name='projects'),
    path(
        'projects/<uuid:project_id>/versions/<uuid:version_id>/understanding/',
        version_understanding,
        name='project-understanding',
    ),
    path('account/api/', include('account.urls')),
    path('project/api/', include('project.urls')),
]
