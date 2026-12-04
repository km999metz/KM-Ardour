/* Native macOS implementation of the GtkFileChooser interface.
 * Copyright (C) 2026 KM Ardour contributors
 * Licensed under the GNU Lesser General Public License, version 2 or later.
 */

#ifndef __GTK_FILE_CHOOSER_QUARTZ_H__
#define __GTK_FILE_CHOOSER_QUARTZ_H__

#include "gtkfilechooserdialog.h"

G_BEGIN_DECLS

GtkWidget *_gtk_file_chooser_quartz_new (void);
void _gtk_file_chooser_quartz_present_dialog (GtkFileChooserDialog *dialog);

G_END_DECLS

#endif
