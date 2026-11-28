#!/usr/bin/sh

# Test account credentials:

# Username	Password	User Type
# csshd		666666		Receiving Point
# csfgs		666666		Branch (Destination Point)
# kj_1		666666		Accountant (Finance Dept)
# zxg_1		666666		Cargo Handler 1 (Loading Bay)
# zxg_2		666666		Cargo Handler 2 (Loading Bay)
# pzqqt		88888888	Administrator

set -e

# Temporarily modify project files
# This step is required before running database migrations
# Otherwise Django will raise errors about missing tables
cat <<EOF | git apply
diff --git a/logistics/common.py b/logistics/common.py
index f29db03..56fa551 100644
--- a/logistics/common.py
+++ b/logistics/common.py
@@ -46,7 +46,7 @@ def is_logged_user_is_goods_yard(request) -> bool:
     """ Check whether the logged-in user belongs to the Goods Yard """
     return get_logged_user_type(request) == User.Types.GoodsYard
 
-def _gen_permission_tree_list(root_pg_=PermissionGroup.objects.get(father__isnull=True)) -> list:
+def _gen_permission_tree_list(root_pg_) -> list:
     """ Generate a list from the hierarchy of all permission groups and permissions for frontend rendering """
     tree_list = []
     for pg in PermissionGroup.objects.filter(father=root_pg_):
@@ -59,7 +59,7 @@ def _gen_permission_tree_list(root_pg_=PermissionGroup.objects.get(father__isnul
         })
     return tree_list
 
-PERMISSION_TREE_LIST = _gen_permission_tree_list()
+PERMISSION_TREE_LIST = []
 
 def login_required(raise_404=False):
     """ Custom decorator for route handlers.
diff --git a/logistics/urls.py b/logistics/urls.py
index 92406c3..8c5aa12 100644
--- a/logistics/urls.py
+++ b/logistics/urls.py
@@ -1,6 +1,5 @@
 from django.urls import path, include
 
-from . import views, apis
 
 # Unused
 def easy_path(view_func):
@@ -8,6 +7,8 @@ def easy_path(view_func):
     return path(view_func.__name__, view_func, name=view_func.__name__)
 
 app_name = "logistics"
+urlpatterns = []
+'''
 urlpatterns = [
     # Authentication
     path("login", views.login, name="login"),
@@ -136,3 +137,4 @@ urlpatterns = [
         ])),
     ])),
 ]
+'''
EOF

# Run database migrations
python3 ./manage.py migrate
# Load initial test data
python3 ./manage.py loaddata init_data.json

# Restore files under logistics/ to their original state
git checkout -- ./logistics

echo "Done!"
