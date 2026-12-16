package com.magna.hmisim;

/** Error reply from the engine, a timeout, or a lost connection. */
public class HmiException extends Exception {
    private static final long serialVersionUID = 1L;

    public HmiException(String message) {
        super(message);
    }
}
