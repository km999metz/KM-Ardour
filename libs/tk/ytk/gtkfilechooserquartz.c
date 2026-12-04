/* Native macOS file panels for Ardour's bundled GTK.
 * Copyright (C) 2026 KM Ardour contributors
 *
 * This library is free software; you can redistribute it and/or modify it
 * under the GNU Lesser General Public License, version 2 or later.
 *
 * Keep the GtkFileChooser interface intact: dialogs, folder buttons and
 * embedded media/session browsers all delegate to this implementation.
 * Embedded browsers keep their application-specific options and preview;
 * their Choose button opens the system panel and displays its selection.
 */

#include "config.h"
#import <Cocoa/Cocoa.h>

#include "gtkbutton.h"
#include "gtklabel.h"
#include "gtkmisc.h"
#include "gtkfilechooserprivate.h"
#include "gtkfilechooserquartz.h"
#include "gtkfilechooserwidget.h"
#include "gtkfilechooserembed.h"
#include "gtkfilechooserutils.h"
#include "gtkfilesystem.h"
#include "gtkintl.h"
#include "gtkalias.h"

typedef struct _GtkFileChooserQuartz GtkFileChooserQuartz;
typedef struct _GtkFileChooserQuartzClass GtkFileChooserQuartzClass;

struct _GtkFileChooserQuartz
{
  GtkVBox parent;
  GtkFileChooserAction action;
  GtkWidget *button;
  GtkWidget *selection_label;
  GtkWidget *preview_widget;
  GtkWidget *extra_widget;
  GtkFileSystem *file_system;
  GFile *folder;
  GSList *files;
  GSList *filters;
  GSList *shortcuts;
  GtkFileFilter *filter;
  gchar *current_name;
  gboolean local_only;
  gboolean multiple;
  gboolean show_hidden;
  gboolean overwrite_confirmation;
  gboolean create_folders;
  gboolean preview_active;
  gboolean preview_label;
  NSSavePanel *panel; /* borrowed while its modal loop is running */
};

struct _GtkFileChooserQuartzClass { GtkVBoxClass parent_class; };

#define GTK_TYPE_FILE_CHOOSER_QUARTZ (_gtk_file_chooser_quartz_get_type ())
#define GTK_FILE_CHOOSER_QUARTZ(o) ((GtkFileChooserQuartz *) (o))

static void chooser_iface_init (GtkFileChooserIface *iface);
static void embed_iface_init (GtkFileChooserEmbedIface *iface);
static gboolean run_panel (GtkFileChooserQuartz *self, const gchar *title);

G_DEFINE_TYPE_WITH_CODE (GtkFileChooserQuartz, _gtk_file_chooser_quartz, GTK_TYPE_VBOX,
                        G_IMPLEMENT_INTERFACE (GTK_TYPE_FILE_CHOOSER, chooser_iface_init)
                        G_IMPLEMENT_INTERFACE (GTK_TYPE_FILE_CHOOSER_EMBED, embed_iface_init))

static void
clear_objects (GSList **list)
{
  g_slist_free_full (*list, g_object_unref);
  *list = NULL;
}

static GSList *
copy_objects (GSList *list)
{
  GSList *copy = g_slist_copy (list);
  GSList *i;
  for (i = copy; i; i = i->next)
    g_object_ref (i->data);
  return copy;
}

static void
update_label (GtkFileChooserQuartz *self)
{
  GString *text = g_string_new (NULL);
  GSList *i;
  guint count = 0;
  for (i = self->files; i; i = i->next)
    {
      gchar *path = g_file_get_parse_name (G_FILE (i->data));
      if (count++) g_string_append_c (text, '\n');
      g_string_append (text, path);
      g_free (path);
      if (count == 8 && i->next)
        {
          g_string_append_printf (text, _("\n… (%u files selected)"), g_slist_length (self->files));
          break;
        }
    }
  if (!text->len && self->folder)
    {
      gchar *path = g_file_get_parse_name (self->folder);
      g_string_append (text, path);
      if (self->current_name && *self->current_name)
        {
          g_string_append_c (text, '/');
          g_string_append (text, self->current_name);
        }
      g_free (path);
    }
  gtk_label_set_text (GTK_LABEL (self->selection_label), text->len ? text->str : _("No file selected"));
  g_string_free (text, TRUE);
  gtk_button_set_label (GTK_BUTTON (self->button),
                       self->action == GTK_FILE_CHOOSER_ACTION_SAVE ? _("Choose Save Location…") :
                       self->action == GTK_FILE_CHOOSER_ACTION_OPEN ?
                         (self->multiple ? _("Choose Files…") : _("Choose File…")) : _("Choose Folder…"));
}

static void
selection_changed (GtkFileChooserQuartz *self)
{
  update_label (self);
  g_signal_emit_by_name (self, "selection-changed");
  g_signal_emit_by_name (self, "update-preview");
}

static gboolean
set_folder (GtkFileChooser *chooser, GFile *file, GError **error)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  GFileInfo *info;
  if (!g_file_is_native (file))
    {
      g_set_error_literal (error, GTK_FILE_CHOOSER_ERROR, GTK_FILE_CHOOSER_ERROR_BAD_FILENAME,
                           _("Select a folder mounted on this Mac."));
      return FALSE;
    }
  info = g_file_query_info (file, G_FILE_ATTRIBUTE_STANDARD_TYPE,
                            G_FILE_QUERY_INFO_NONE, NULL, error);
  if (!info) return FALSE;
  if (g_file_info_get_file_type (info) != G_FILE_TYPE_DIRECTORY)
    {
      g_object_unref (info);
      g_set_error_literal (error, GTK_FILE_CHOOSER_ERROR, GTK_FILE_CHOOSER_ERROR_BAD_FILENAME,
                           _("The selected location is not a folder."));
      return FALSE;
    }
  g_object_unref (info);
  if (self->folder && g_file_equal (self->folder, file)) return TRUE;
  g_set_object (&self->folder, file);
  clear_objects (&self->files);
  g_signal_emit_by_name (self, "current-folder-changed");
  selection_changed (self);
  return TRUE;
}

static GFile *
get_folder (GtkFileChooser *chooser)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  return self->folder ? g_object_ref (self->folder) : NULL;
}

static void
set_name (GtkFileChooser *chooser, const gchar *name)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  g_free (self->current_name);
  self->current_name = g_strdup (name);
  clear_objects (&self->files);
  selection_changed (self);
}

static gboolean
select_file (GtkFileChooser *chooser, GFile *file, GError **error)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  GSList *i;
  GFile *parent;
  GFileInfo *info;
  if (!g_file_is_native (file))
    {
      g_set_error_literal (error, GTK_FILE_CHOOSER_ERROR, GTK_FILE_CHOOSER_ERROR_BAD_FILENAME,
                           _("Select a file mounted on this Mac."));
      return FALSE;
    }
  if (self->action == GTK_FILE_CHOOSER_ACTION_OPEN || self->action == GTK_FILE_CHOOSER_ACTION_SELECT_FOLDER)
    {
      gboolean directory;
      info = g_file_query_info (file, G_FILE_ATTRIBUTE_STANDARD_TYPE,
                                G_FILE_QUERY_INFO_NONE, NULL, error);
      if (!info) return FALSE;
      directory = g_file_info_get_file_type (info) == G_FILE_TYPE_DIRECTORY;
      g_object_unref (info);
      if (self->action == GTK_FILE_CHOOSER_ACTION_OPEN && directory)
        return set_folder (chooser, file, error);
      if (self->action == GTK_FILE_CHOOSER_ACTION_SELECT_FOLDER && !directory)
        {
          g_set_error_literal (error, GTK_FILE_CHOOSER_ERROR, GTK_FILE_CHOOSER_ERROR_BAD_FILENAME,
                               _("The selected location is not a folder."));
          return FALSE;
        }
    }
  for (i = self->files; i; i = i->next)
    if (g_file_equal (G_FILE (i->data), file)) return TRUE;
  if (!self->multiple) clear_objects (&self->files);
  self->files = g_slist_append (self->files, g_object_ref (file));
  parent = g_file_get_parent (file);
  if (parent)
    {
      gboolean changed = !self->folder || !g_file_equal (self->folder, parent);
      g_set_object (&self->folder, parent);
      g_object_unref (parent);
      if (changed) g_signal_emit_by_name (self, "current-folder-changed");
    }
  g_free (self->current_name);
  self->current_name = g_file_get_basename (file);
  selection_changed (self);
  return TRUE;
}

static void
unselect_file (GtkFileChooser *chooser, GFile *file)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  GSList *i;
  for (i = self->files; i; i = i->next)
    if (g_file_equal (G_FILE (i->data), file))
      {
        g_object_unref (i->data);
        self->files = g_slist_delete_link (self->files, i);
        selection_changed (self);
        return;
      }
}

static void
select_all (GtkFileChooser *chooser)
{
  /* Selection is made in NSOpenPanel (including Command-A). There is no
   * independent GTK directory listing to expand into a selection. */
  (void) chooser;
}

static void
unselect_all (GtkFileChooser *chooser)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  clear_objects (&self->files);
  g_clear_pointer (&self->current_name, g_free);
  selection_changed (self);
}

static GSList *
get_files (GtkFileChooser *chooser)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  if (self->files) return copy_objects (self->files);
  if (self->folder && self->action == GTK_FILE_CHOOSER_ACTION_SELECT_FOLDER)
    return g_slist_append (NULL, g_object_ref (self->folder));
  if (self->folder && self->current_name && *self->current_name &&
      (self->action == GTK_FILE_CHOOSER_ACTION_SAVE || self->action == GTK_FILE_CHOOSER_ACTION_CREATE_FOLDER))
    return g_slist_append (NULL, g_file_get_child (self->folder, self->current_name));
  return NULL;
}

static GFile *
get_preview (GtkFileChooser *chooser)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  return self->files ? g_object_ref (self->files->data) : NULL;
}

static GtkFileSystem *
get_file_system (GtkFileChooser *chooser)
{
  return GTK_FILE_CHOOSER_QUARTZ (chooser)->file_system;
}

static void
set_filter (GtkFileChooserQuartz *self, GtkFileFilter *filter)
{
  if (self->filter == filter) return;
  if (filter) g_object_ref_sink (filter);
  g_clear_object (&self->filter);
  self->filter = filter;
  g_object_notify (G_OBJECT (self), "filter");
}

static void
add_filter (GtkFileChooser *chooser, GtkFileFilter *filter)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  if (g_slist_find (self->filters, filter)) return;
  self->filters = g_slist_append (self->filters, g_object_ref_sink (filter));
  if (!self->filter) set_filter (self, filter);
}

static void
remove_filter (GtkFileChooser *chooser, GtkFileFilter *filter)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  GSList *item = g_slist_find (self->filters, filter);
  if (!item) return;
  self->filters = g_slist_delete_link (self->filters, item);
  if (self->filter == filter)
    set_filter (self, self->filters ? self->filters->data : NULL);
  g_object_unref (filter);
}

static GSList *
list_filters (GtkFileChooser *chooser)
{
  return g_slist_copy (GTK_FILE_CHOOSER_QUARTZ (chooser)->filters);
}

static gboolean
add_shortcut (GtkFileChooser *chooser, GFile *file, GError **error)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  GSList *i;
  (void) error;
  for (i = self->shortcuts; i; i = i->next)
    if (g_file_equal (G_FILE (i->data), file)) return TRUE;
  self->shortcuts = g_slist_append (self->shortcuts, g_object_ref (file));
  return TRUE;
}

static gboolean
remove_shortcut (GtkFileChooser *chooser, GFile *file, GError **error)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (chooser);
  GSList *i;
  (void) error;
  for (i = self->shortcuts; i; i = i->next)
    if (g_file_equal (G_FILE (i->data), file))
      {
        g_object_unref (i->data);
        self->shortcuts = g_slist_delete_link (self->shortcuts, i);
        return TRUE;
      }
  return FALSE;
}

static GSList *
list_shortcuts (GtkFileChooser *chooser)
{
  return copy_objects (GTK_FILE_CHOOSER_QUARTZ (chooser)->shortcuts);
}

static void
chooser_iface_init (GtkFileChooserIface *iface)
{
  iface->set_current_folder = set_folder;
  iface->get_current_folder = get_folder;
  iface->set_current_name = set_name;
  iface->select_file = select_file;
  iface->unselect_file = unselect_file;
  iface->select_all = select_all;
  iface->unselect_all = unselect_all;
  iface->get_files = get_files;
  iface->get_preview_file = get_preview;
  iface->get_file_system = get_file_system;
  iface->add_filter = add_filter;
  iface->remove_filter = remove_filter;
  iface->list_filters = list_filters;
  iface->add_shortcut_folder = add_shortcut;
  iface->remove_shortcut_folder = remove_shortcut;
  iface->list_shortcut_folders = list_shortcuts;
}

static void
default_size (GtkFileChooserEmbed *embed, gint *width, gint *height)
{
  (void) embed;
  *width = 480;
  *height = 140;
}

static gboolean
should_respond (GtkFileChooserEmbed *embed)
{
  GSList *files = get_files (GTK_FILE_CHOOSER (embed));
  gboolean result = files != NULL;
  clear_objects (&files);
  return result;
}

static void
initial_focus (GtkFileChooserEmbed *embed)
{
  gtk_widget_grab_focus (GTK_FILE_CHOOSER_QUARTZ (embed)->button);
}

static void
embed_iface_init (GtkFileChooserEmbedIface *iface)
{
  iface->get_default_size = default_size;
  iface->should_respond = should_respond;
  iface->initial_focus = initial_focus;
}

static void
set_child (GtkFileChooserQuartz *self, GtkWidget **slot, GtkWidget *widget)
{
  if (*slot == widget) return;
  if (*slot) gtk_container_remove (GTK_CONTAINER (self), *slot);
  *slot = widget;
  if (widget)
    {
      gtk_box_pack_start (GTK_BOX (self), widget, FALSE, FALSE, 4);
      gtk_widget_show (widget);
    }
}

static void
set_property (GObject *object, guint id, const GValue *value, GParamSpec *pspec)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (object);
  switch (id)
    {
    case GTK_FILE_CHOOSER_PROP_ACTION:
      self->action = g_value_get_enum (value);
      if (self->action == GTK_FILE_CHOOSER_ACTION_SAVE || self->action == GTK_FILE_CHOOSER_ACTION_CREATE_FOLDER)
        self->multiple = FALSE;
      break;
    case GTK_FILE_CHOOSER_PROP_FILE_SYSTEM_BACKEND: break;
    case GTK_FILE_CHOOSER_PROP_FILTER: set_filter (self, g_value_get_object (value)); break;
    case GTK_FILE_CHOOSER_PROP_LOCAL_ONLY: self->local_only = g_value_get_boolean (value); break;
    case GTK_FILE_CHOOSER_PROP_SELECT_MULTIPLE:
      self->multiple = g_value_get_boolean (value) &&
        self->action != GTK_FILE_CHOOSER_ACTION_SAVE && self->action != GTK_FILE_CHOOSER_ACTION_CREATE_FOLDER;
      if (!self->multiple && self->files && self->files->next)
        clear_objects (&self->files->next);
      break;
    case GTK_FILE_CHOOSER_PROP_SHOW_HIDDEN: self->show_hidden = g_value_get_boolean (value); break;
    case GTK_FILE_CHOOSER_PROP_DO_OVERWRITE_CONFIRMATION: self->overwrite_confirmation = g_value_get_boolean (value); break;
    case GTK_FILE_CHOOSER_PROP_CREATE_FOLDERS: self->create_folders = g_value_get_boolean (value); break;
    case GTK_FILE_CHOOSER_PROP_PREVIEW_WIDGET: set_child (self, &self->preview_widget, g_value_get_object (value)); break;
    case GTK_FILE_CHOOSER_PROP_EXTRA_WIDGET: set_child (self, &self->extra_widget, g_value_get_object (value)); break;
    case GTK_FILE_CHOOSER_PROP_PREVIEW_WIDGET_ACTIVE: self->preview_active = g_value_get_boolean (value); break;
    case GTK_FILE_CHOOSER_PROP_USE_PREVIEW_LABEL: self->preview_label = g_value_get_boolean (value); break;
    default: G_OBJECT_WARN_INVALID_PROPERTY_ID (object, id, pspec); return;
    }
  if (self->preview_widget)
    {
      gtk_widget_set_no_show_all (self->preview_widget, !self->preview_active);
      if (self->preview_active) gtk_widget_show (self->preview_widget);
      else gtk_widget_hide (self->preview_widget);
    }
  update_label (self);
}

static void
get_property (GObject *object, guint id, GValue *value, GParamSpec *pspec)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (object);
  switch (id)
    {
    case GTK_FILE_CHOOSER_PROP_ACTION: g_value_set_enum (value, self->action); break;
    case GTK_FILE_CHOOSER_PROP_FILE_SYSTEM_BACKEND: g_value_set_string (value, NULL); break;
    case GTK_FILE_CHOOSER_PROP_FILTER: g_value_set_object (value, self->filter); break;
    case GTK_FILE_CHOOSER_PROP_LOCAL_ONLY: g_value_set_boolean (value, self->local_only); break;
    case GTK_FILE_CHOOSER_PROP_SELECT_MULTIPLE: g_value_set_boolean (value, self->multiple); break;
    case GTK_FILE_CHOOSER_PROP_SHOW_HIDDEN: g_value_set_boolean (value, self->show_hidden); break;
    case GTK_FILE_CHOOSER_PROP_DO_OVERWRITE_CONFIRMATION: g_value_set_boolean (value, self->overwrite_confirmation); break;
    case GTK_FILE_CHOOSER_PROP_CREATE_FOLDERS: g_value_set_boolean (value, self->create_folders); break;
    case GTK_FILE_CHOOSER_PROP_PREVIEW_WIDGET: g_value_set_object (value, self->preview_widget); break;
    case GTK_FILE_CHOOSER_PROP_EXTRA_WIDGET: g_value_set_object (value, self->extra_widget); break;
    case GTK_FILE_CHOOSER_PROP_PREVIEW_WIDGET_ACTIVE: g_value_set_boolean (value, self->preview_active); break;
    case GTK_FILE_CHOOSER_PROP_USE_PREVIEW_LABEL: g_value_set_boolean (value, self->preview_label); break;
    default: G_OBJECT_WARN_INVALID_PROPERTY_ID (object, id, pspec); break;
    }
}

static void
finalize (GObject *object)
{
  GtkFileChooserQuartz *self = GTK_FILE_CHOOSER_QUARTZ (object);
  clear_objects (&self->files);
  clear_objects (&self->filters);
  clear_objects (&self->shortcuts);
  g_clear_object (&self->folder);
  g_clear_object (&self->filter);
  g_clear_object (&self->file_system);
  g_free (self->current_name);
  G_OBJECT_CLASS (_gtk_file_chooser_quartz_parent_class)->finalize (object);
}

static void
choose_clicked (GtkButton *button, GtkFileChooserQuartz *self)
{
  GtkWidget *top = gtk_widget_get_toplevel (GTK_WIDGET (self));
  (void) button;
  g_object_ref (self);
  run_panel (self, GTK_IS_WINDOW (top) ? gtk_window_get_title (GTK_WINDOW (top)) : NULL);
  g_object_unref (self);
}

static void
_gtk_file_chooser_quartz_class_init (GtkFileChooserQuartzClass *klass)
{
  GObjectClass *object_class = G_OBJECT_CLASS (klass);
  object_class->set_property = set_property;
  object_class->get_property = get_property;
  object_class->finalize = finalize;
  _gtk_file_chooser_install_properties (object_class);
}

static void
_gtk_file_chooser_quartz_init (GtkFileChooserQuartz *self)
{
  self->action = GTK_FILE_CHOOSER_ACTION_OPEN;
  self->local_only = TRUE;
  self->create_folders = TRUE;
  self->preview_active = TRUE;
  self->preview_label = TRUE;
  self->file_system = _gtk_file_system_new ();
  self->button = gtk_button_new_with_label (_("Choose File…"));
  self->selection_label = gtk_label_new (_("No file selected"));
  gtk_label_set_selectable (GTK_LABEL (self->selection_label), TRUE);
  gtk_label_set_ellipsize (GTK_LABEL (self->selection_label), PANGO_ELLIPSIZE_MIDDLE);
  gtk_misc_set_alignment (GTK_MISC (self->selection_label), 0, 0);
  gtk_box_set_spacing (GTK_BOX (self), 8);
  gtk_box_pack_start (GTK_BOX (self), self->button, FALSE, FALSE, 0);
  gtk_box_pack_start (GTK_BOX (self), self->selection_label, FALSE, FALSE, 0);
  gtk_widget_show (self->button);
  gtk_widget_show (self->selection_label);
  g_signal_connect (self->button, "clicked", G_CALLBACK (choose_clicked), self);
}

/* Cocoa uses UTF-8 NSString paths; GFile keeps filesystem names and URI
 * conversion on the GTK side. No shell, AppleScript or filename quoting. */
static NSString *
string_from_utf8 (const gchar *text)
{
  return text ? [NSString stringWithUTF8String:text] : nil;
}

static void
append_menu_item (NSPopUpButton *menu, NSString *title)
{
  /* NSPopUpButton's addItemWithTitle replaces an existing identical title.
   * GTK permits duplicate filter labels, so preserve their separate indices. */
  NSMenuItem *item = [[[NSMenuItem alloc] initWithTitle:title action:NULL keyEquivalent:@""] autorelease];
  [[menu menu] addItem:item];
}

@interface KMFilePanelDelegate : NSObject <NSOpenSavePanelDelegate>
{
@public
  GtkFileChooserQuartz *chooser;
  NSSavePanel *panel;
  NSPopUpButton *filter_menu;
  NSPopUpButton *shortcut_menu;
}
- (void)filterChanged:(id)sender;
- (void)shortcutChanged:(id)sender;
@end

@implementation KMFilePanelDelegate
- (BOOL)panel:(id)sender shouldEnableURL:(NSURL *)url
{
  NSNumber *directory = nil;
  GtkFileFilterInfo info = { 0, NULL, NULL, NULL, NULL };
  gchar *uri;
  gchar *type;
  gchar *mime;
  gboolean result;
  (void) sender;
  if (!chooser->filter) return YES;
  [url getResourceValue:&directory forKey:NSURLIsDirectoryKey error:nil];
  if ([directory boolValue]) return YES;
  info.filename = [[url path] fileSystemRepresentation];
  info.display_name = [[[url path] lastPathComponent] UTF8String];
  uri = g_filename_to_uri (info.filename, NULL, NULL);
  type = g_content_type_guess (info.filename, NULL, 0, NULL);
  mime = type ? g_content_type_get_mime_type (type) : NULL;
  info.uri = uri;
  info.mime_type = mime;
  info.contains = GTK_FILE_FILTER_FILENAME | GTK_FILE_FILTER_DISPLAY_NAME;
  if (uri) info.contains |= GTK_FILE_FILTER_URI;
  if (mime) info.contains |= GTK_FILE_FILTER_MIME_TYPE;
  result = gtk_file_filter_filter (chooser->filter, &info);
  g_free (uri);
  g_free (type);
  g_free (mime);
  return result;
}
- (void)filterChanged:(id)sender
{
  GtkFileFilter *filter = g_slist_nth_data (chooser->filters, [filter_menu indexOfSelectedItem]);
  (void) sender;
  if (filter) g_object_set (chooser, "filter", filter, NULL);
  [panel validateVisibleColumns];
}
- (void)shortcutChanged:(id)sender
{
  NSInteger index = [shortcut_menu indexOfSelectedItem];
  GFile *file;
  gchar *path;
  (void) sender;
  if (index <= 0) return;
  file = g_slist_nth_data (chooser->shortcuts, index - 1);
  path = file ? g_file_get_path (file) : NULL;
  if (path) [panel setDirectoryURL:[NSURL fileURLWithPath:string_from_utf8 (path) isDirectory:YES]];
  g_free (path);
}
@end

static gboolean
run_panel (GtkFileChooserQuartz *self, const gchar *title)
{
  NSAutoreleasePool *pool;
  NSSavePanel *panel;
  KMFilePanelDelegate *delegate;
  NSView *accessory;
  GSList *i;
  gchar *folder;
  gboolean accepted;
  gint rows;

  if (self->panel)
    {
      [self->panel makeKeyAndOrderFront:nil];
      return FALSE;
    }
  g_object_ref (self);
  pool = [[NSAutoreleasePool alloc] init];
  panel = self->action == GTK_FILE_CHOOSER_ACTION_SAVE ? [NSSavePanel savePanel] : [NSOpenPanel openPanel];
  self->panel = panel;
  [panel setTitle:string_from_utf8 (title ? title : _("Choose a File"))];
  [panel setCanCreateDirectories:self->create_folders];
  [panel setShowsHiddenFiles:self->show_hidden];
  [panel setTreatsFilePackagesAsDirectories:NO];
  if (self->action != GTK_FILE_CHOOSER_ACTION_SAVE)
    {
      NSOpenPanel *open = (NSOpenPanel *) panel;
      [open setCanChooseFiles:self->action == GTK_FILE_CHOOSER_ACTION_OPEN];
      [open setCanChooseDirectories:self->action != GTK_FILE_CHOOSER_ACTION_OPEN];
      [open setAllowsMultipleSelection:self->multiple];
      [open setResolvesAliases:YES];
    }
  else
    {
      [panel setCanSelectHiddenExtension:YES];
      if (self->current_name) [panel setNameFieldStringValue:string_from_utf8 (self->current_name)];
    }
  folder = self->folder ? g_file_get_path (self->folder) : NULL;
  if (folder) [panel setDirectoryURL:[NSURL fileURLWithPath:string_from_utf8 (folder) isDirectory:YES]];
  g_free (folder);

  delegate = [[KMFilePanelDelegate alloc] init];
  delegate->chooser = self;
  delegate->panel = panel;
  [panel setDelegate:delegate];

  rows = (self->filters ? 1 : 0) + (self->shortcuts ? 1 : 0);
  accessory = [[[NSView alloc] initWithFrame:NSMakeRect (0, 0, 420, rows * 34)] autorelease];
  rows = 0;
  if (self->filters)
    {
      NSInteger selected = 0;
      NSInteger index = 0;
      delegate->filter_menu = [[[NSPopUpButton alloc] initWithFrame:NSMakeRect (0, rows++ * 34, 420, 28) pullsDown:NO] autorelease];
      for (i = self->filters; i; i = i->next, ++index)
        {
          const gchar *name = gtk_file_filter_get_name (GTK_FILE_FILTER (i->data));
          append_menu_item (delegate->filter_menu, string_from_utf8 (name ? name : _("Files")));
          if (self->filter == i->data) selected = index;
        }
      [delegate->filter_menu selectItemAtIndex:selected];
      [delegate->filter_menu setTarget:delegate];
      [delegate->filter_menu setAction:@selector(filterChanged:)];
      [accessory addSubview:delegate->filter_menu];
    }
  if (self->shortcuts)
    {
      delegate->shortcut_menu = [[[NSPopUpButton alloc] initWithFrame:NSMakeRect (0, rows++ * 34, 420, 28) pullsDown:NO] autorelease];
      append_menu_item (delegate->shortcut_menu, string_from_utf8 (_("Go to Folder…")));
      for (i = self->shortcuts; i; i = i->next)
        {
          gchar *path = g_file_get_parse_name (G_FILE (i->data));
          append_menu_item (delegate->shortcut_menu, string_from_utf8 (path));
          g_free (path);
        }
      [delegate->shortcut_menu setTarget:delegate];
      [delegate->shortcut_menu setAction:@selector(shortcutChanged:)];
      [accessory addSubview:delegate->shortcut_menu];
    }
  if (rows) [panel setAccessoryView:accessory];

  /* AppKit supplies its own modal loop, overwrite confirmation, keyboard
   * navigation and standard sidebar. The audio engine remains on its own
   * realtime thread. Commit the selection only after the user accepts. */
  accepted = [panel runModal] == NSModalResponseOK;
  if (accepted)
    {
      NSArray *urls = self->action == GTK_FILE_CHOOSER_ACTION_SAVE ?
        [NSArray arrayWithObject:[panel URL]] : [(NSOpenPanel *) panel URLs];
      GFile *new_folder = [panel directoryURL] ?
        g_file_new_for_path ([[[panel directoryURL] path] fileSystemRepresentation]) : NULL;
      clear_objects (&self->files);
      for (NSURL *url in urls)
        self->files = g_slist_append (self->files,
                                     g_file_new_for_path ([[url path] fileSystemRepresentation]));
      if (new_folder)
        {
          g_set_object (&self->folder, new_folder);
          g_object_unref (new_folder);
        }
      g_free (self->current_name);
      self->current_name = self->files ? g_file_get_basename (G_FILE (self->files->data)) : NULL;
    }
  [panel setDelegate:nil];
  [panel setAccessoryView:nil];
  self->panel = nil;
  [delegate release];
  [pool drain];

  if (accepted)
    {
      g_signal_emit_by_name (self, "current-folder-changed");
      selection_changed (self);
    }
  g_object_unref (self);
  return accepted;
}

GtkWidget *
_gtk_file_chooser_quartz_new (void)
{
  return g_object_new (GTK_TYPE_FILE_CHOOSER_QUARTZ, NULL);
}

static GtkFileChooserQuartz *
dialog_chooser (GtkFileChooserDialog *dialog)
{
  GtkFileChooserWidget *widget = GTK_FILE_CHOOSER_WIDGET (dialog->priv->widget);
  return GTK_FILE_CHOOSER_QUARTZ (widget->priv->impl);
}

static gboolean
present_dialog_idle (gpointer data)
{
  GtkFileChooserDialog *dialog = GTK_FILE_CHOOSER_DIALOG (data);
  gint response = GTK_RESPONSE_CANCEL;
  gboolean accepted;
  GList *buttons;
  GList *i;
  g_object_set_data (G_OBJECT (dialog), "km-native-panel-pending", NULL);
  if (!gtk_widget_get_visible (GTK_WIDGET (dialog))) return FALSE;

  accepted = run_panel (dialog_chooser (dialog), gtk_window_get_title (GTK_WINDOW (dialog)));
  if (accepted)
    {
      response = GTK_RESPONSE_ACCEPT;
      buttons = gtk_container_get_children (GTK_CONTAINER (GTK_DIALOG (dialog)->action_area));
      for (i = buttons; i; i = i->next)
        {
          gint candidate = gtk_dialog_get_response_for_widget (GTK_DIALOG (dialog), GTK_WIDGET (i->data));
          if (candidate == GTK_RESPONSE_ACCEPT || candidate == GTK_RESPONSE_OK ||
              candidate == GTK_RESPONSE_YES || candidate == GTK_RESPONSE_APPLY)
            {
              response = candidate;
              break;
            }
        }
      g_list_free (buttons);
    }
  if (gtk_widget_get_visible (GTK_WIDGET (dialog)))
    gtk_dialog_response (GTK_DIALOG (dialog), response);
  return FALSE;
}

void
_gtk_file_chooser_quartz_present_dialog (GtkFileChooserDialog *dialog)
{
  GtkFileChooserQuartz *self = dialog_chooser (dialog);
  if (self->panel)
    {
      [self->panel makeKeyAndOrderFront:nil];
      return;
    }
  if (!gtk_widget_get_visible (GTK_WIDGET (dialog)))
    {
      gtk_widget_show (GTK_WIDGET (dialog));
      return;
    }
  if (g_object_get_data (G_OBJECT (dialog), "km-native-panel-pending")) return;
  g_object_set_data (G_OBJECT (dialog), "km-native-panel-pending", GINT_TO_POINTER (1));
  /* GtkDialog::run installs its response handler after show() returns. */
  g_idle_add_full (G_PRIORITY_DEFAULT_IDLE, present_dialog_idle,
                   g_object_ref (dialog), g_object_unref);
}
