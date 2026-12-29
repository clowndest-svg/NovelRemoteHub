package com.moshushuge.reader;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * 零外部依赖只读 APK ContentProvider：
 * 仅暴露应用私有 updates/update.apk 给系统安装器（兼容 Android 7–15），杜绝路径穿越。
 */
public final class ApkFileProvider extends ContentProvider {
    public static final String AUTHORITY = "com.moshushuge.reader.apkprovider";
    public static final String UPDATE_PATH = "/update.apk";
    private static final String APK_MIME = "application/vnd.android.package-archive";

    public static Uri buildUpdateUri() {
        return Uri.parse("content://" + AUTHORITY + UPDATE_PATH);
    }

    public static File getUpdateFile(Context context) {
        File dir = new File(context.getFilesDir(), "updates");
        return new File(dir, "update.apk");
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        if (!UPDATE_PATH.equals(uri.getPath()) || getContext() == null) {
            return null;
        }
        File file = getUpdateFile(getContext());
        if (!file.isFile()) {
            return null;
        }
        String[] cols = (projection != null && projection.length > 0)
                ? projection
                : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(cols, 1);
        Object[] row = new Object[cols.length];
        for (int i = 0; i < cols.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) {
                row[i] = "moshu-shuge-update.apk";
            } else if (OpenableColumns.SIZE.equals(cols[i])) {
                row[i] = file.length();
            } else {
                row[i] = null;
            }
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override
    public String getType(Uri uri) {
        return UPDATE_PATH.equals(uri.getPath()) ? APK_MIME : null;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!UPDATE_PATH.equals(uri.getPath()) || !"r".equals(mode) || getContext() == null) {
            throw new FileNotFoundException("Unsupported URI or mode");
        }
        File file = getUpdateFile(getContext());
        if (!file.isFile()) {
            throw new FileNotFoundException("Update APK not found");
        }
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("Read-only provider");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("Read-only provider");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("Read-only provider");
    }
}
