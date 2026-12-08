from django.views.generic import TemplateView


class AuthPageView(TemplateView):
    # The template is only the frontend shell. Account data is fetched from the API.
    template_name = "auth.html"


class ProjectWorkspaceView(TemplateView):
    template_name = "projects.html"
