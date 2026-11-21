package br.com.neo.android;

import android.accessibilityservice.AccessibilityService;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import java.util.List;

public class NeoAccessibilityService extends AccessibilityService {
    private static volatile NeoAccessibilityService active;
    static NeoAccessibilityService instance() { return active; }

    @Override protected void onServiceConnected() { super.onServiceConnected(); active = this; }
    @Override public void onInterrupt() { }
    @Override public void onAccessibilityEvent(AccessibilityEvent event) {
        // Nenhuma captura, registro ou transmissão automática de conteúdo da tela.
    }
    @Override public void onDestroy() { if (active == this) active = null; super.onDestroy(); }

    boolean clickVisibleText(String label) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;
        try {
            List<AccessibilityNodeInfo> found = root.findAccessibilityNodeInfosByText(label);
            for (AccessibilityNodeInfo n : found) {
                AccessibilityNodeInfo parent = n;
                for (int i=0; i<5 && parent!=null; i++, parent=parent.getParent()) {
                    if (parent.isVisibleToUser() && parent.isClickable()) {
                        return parent.performAction(AccessibilityNodeInfo.ACTION_CLICK);
                    }
                }
            }
            return false;
        } finally { root.recycle(); }
    }
}
